#!/usr/bin/env python3
"""
philips_tv.py — control a Philips Titan OS / Android TV over the JointSpace v6 API.

Your TV (43PUS7608/12) uses "digest_auth_pairing" over HTTPS on port 1926, so you
must PAIR once. Pairing shows a PIN on the TV; you type it here; you get a saved
key in tv_creds.json. After that, every command authenticates with that key.

Only dependency: requests.  Install one of:
    sudo apt install python3-requests          # simplest on Ubuntu
    # or:  python3 -m venv .venv && . .venv/bin/activate && pip install requests

Usage:
    python3 philips_tv.py --host 192.168.1.37 info        # read system info (no pairing needed)
    python3 philips_tv.py --host 192.168.1.37 pair        # pair (do this once)
    python3 philips_tv.py standby                          # toggle power/standby
    python3 philips_tv.py key VolumeUp                     # send any remote key
    python3 philips_tv.py volume                           # read current volume
    python3 philips_tv.py apps                             # list installed apps
    python3 philips_tv.py current                          # what's on screen now
    python3 philips_tv.py launch org.droidtv.playtv        # launch an app by package name

After the first --host, it's remembered in tv_creds.json so you can drop it.
Common keys: Standby Home Back Confirm CursorUp CursorDown CursorLeft CursorRight
             VolumeUp VolumeDown Mute Play Pause Stop Source Digit0..Digit9
"""
import argparse, base64, hashlib, hmac, json, random, string, sys, os
from pathlib import Path

try:
    import requests
    from requests.auth import HTTPDigestAuth
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)  # TV uses a self-signed cert
except ImportError:
    sys.exit("Missing 'requests'. Install it:  sudo apt install python3-requests")

# Shared secrets used only to sign the on-screen PIN. The first is the Titan OS / modern key
# (used by the openHAB Titan OS binding and ha-philipsjs); the second is the older Android-TV key.
# We try the modern one first. Each is base64-decoded to bytes before use as the HMAC key.
SECRETS = [
    "ZmVay1EQVFOaZhwQ4Kv81ypLAZNczV9sG4KkseXWn1NEk6cXmPKO/MCa9sryslvLCFMnNe4Z4CPXzToowvhHvA==",
    "JCqdN5AcnAHgJYseUn7ER5k3qgtemfUvMRghQpTfTZq7Cvv8EPQPqfz6dDxPQPSu4gKFPWkJGw32zyASgJkHwCjU",
]

CREDS = Path(__file__).with_name("tv_creds.json")   # stores host + device id + key (git-ignored)
TIMEOUT = 5


def load():
    try:
        return json.loads(CREDS.read_text())
    except Exception:
        return {}


def save(d):
    CREDS.write_text(json.dumps(d, indent=2))


def base(host):
    return f"https://{host}:1926/6/"


def device_spec(device_id):
    # Identifies "us" to the TV. device_name/app_name are cosmetic (shown in the TV's device list).
    return {"device_name": "hadi-laptop", "device_os": "Android", "app_name": "TVCtl",
            "type": "native", "app_id": "app.id", "id": device_id}


def candidate_signatures(timestamp, pin):
    # The TV signs (timestamp + pin) with HMAC-SHA1 and compares. We try each secret and each
    # known encoding. The Titan OS form (raw-digest base64, modern secret) is first.
    out = []
    msg = (str(timestamp) + str(pin)).encode()
    for secret_b64 in SECRETS:
        mac = hmac.new(base64.b64decode(secret_b64), msg, hashlib.sha1)
        hexd = mac.hexdigest()
        out.append(base64.b64encode(mac.digest()).decode())   # base64 of raw 20-byte digest (Titan OS)
        out.append(base64.b64encode(hexd.encode()).decode())  # base64 of the hex text (older form)
    return out


def pair(host):
    device_id = "".join(random.SystemRandom().choice(string.ascii_letters + string.digits) for _ in range(16))
    spec = device_spec(device_id)

    # Step 1: ask the TV to start pairing. It replies with a timestamp + a one-time auth_key,
    # and shows a 4-digit PIN on the screen.
    r = requests.post(base(host) + "pair/request",
                      json={"scope": ["read", "write", "control"], "device": spec},
                      verify=False, timeout=TIMEOUT).json()
    if r.get("error_id") != "SUCCESS":
        sys.exit(f"Pair request refused by TV: {r}")
    timestamp, auth_key = r["timestamp"], r["auth_key"]
    print("A PIN should now be on your TV screen.")
    pin = input("Enter the PIN: ").strip()

    # Step 2: prove we saw the PIN by signing it. Try each known signature encoding against the
    # same pairing session until the TV accepts one.
    last = None
    for sig in candidate_signatures(timestamp, pin):
        grant = {"auth": {"auth_AppId": "1", "auth_appId": "1", "pin": pin,
                          "auth_timestamp": timestamp, "auth_signature": sig, "auth_key": auth_key},
                 "device": spec}
        g = requests.post(base(host) + "pair/grant", json=grant,
                          auth=HTTPDigestAuth(device_id, auth_key), verify=False, timeout=TIMEOUT)
        body = g.json() if g.text.strip() else {}
        if g.status_code == 200 and body.get("error_id") == "SUCCESS":
            # The TV may hand back a fresh key to use from now on; prefer it if present.
            final_key = body.get("auth_key") or auth_key
            save({"host": host, "user": device_id, "pass": final_key})
            print(f"Paired! Credentials saved to {CREDS}")
            return
        last = f"HTTP {g.status_code} {g.text}"
        if body.get("error_id") == "CONCURRENT_PAIRING":
            sys.exit("TV is briefly locked from a previous attempt (CONCURRENT_PAIRING). "
                     "Wait ~30s, then run pair again with the new PIN.")
    sys.exit(f"Pairing failed. Last response: {last}\n"
             "If INVALID_PIN, re-run and type the NEW pin shown this run.")


def api(cfg, method, path, body=None):
    auth = HTTPDigestAuth(cfg["user"], cfg["pass"]) if cfg.get("user") else None
    r = requests.request(method, base(cfg["host"]) + path, json=body,
                         auth=auth, verify=False, timeout=TIMEOUT)
    r.raise_for_status()
    text = r.text.strip()
    if not text:                 # many commands (e.g. input/key) return 200 with an empty body
        return {}
    try:
        return r.json()
    except ValueError:
        return {"raw": text}     # non-JSON body: hand it back rather than crashing


def need_creds(args):
    cfg = load()
    if args.host:
        cfg["host"] = args.host
    if not cfg.get("host"):
        sys.exit("No host. Run once with --host <TV_IP>.")
    return cfg


def main():
    p = argparse.ArgumentParser(description="Control a Philips Titan OS TV.")
    p.add_argument("--host", help="TV IP, e.g. 192.168.1.37 (remembered after first use)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    sub.add_parser("pair")
    sub.add_parser("standby")
    sub.add_parser("volume")
    sub.add_parser("apps")
    sub.add_parser("current")
    k = sub.add_parser("key"); k.add_argument("name")
    l = sub.add_parser("launch"); l.add_argument("package")
    args = p.parse_args()

    if args.cmd == "info":
        cfg = need_creds(args)
        print(json.dumps(requests.get(base(cfg["host"]) + "system", verify=False, timeout=TIMEOUT).json(), indent=2))
        return
    if args.cmd == "pair":
        cfg = need_creds(args)
        pair(cfg["host"]); return

    cfg = need_creds(args)
    if not cfg.get("user"):
        sys.exit("Not paired yet. Run:  python3 philips_tv.py --host <IP> pair")

    if args.cmd == "standby":
        api(cfg, "POST", "input/key", {"key": "Standby"}); print("Sent Standby.")
    elif args.cmd == "key":
        api(cfg, "POST", "input/key", {"key": args.name}); print(f"Sent {args.name}.")
    elif args.cmd == "volume":
        print(json.dumps(api(cfg, "GET", "audio/volume"), indent=2))
    elif args.cmd == "current":
        print(json.dumps(api(cfg, "GET", "activities/current"), indent=2))
    elif args.cmd == "apps":
        try:
            data = api(cfg, "GET", "applications")
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 403:
                sys.exit("This TV blocks the app list (403) — normal on Titan OS. "
                         "We'll open apps with Home + navigation keys instead.")
            raise
        for a in data.get("applications", []):
            pkg = a.get("intent", {}).get("component", {}).get("packageName", "?")
            print(f'{a.get("label","?"):30} {pkg}')
    elif args.cmd == "launch":
        # Reuse the stored intent for that package, so className/action are correct.
        apps = api(cfg, "GET", "applications").get("applications", [])
        match = next((a for a in apps if a.get("intent", {}).get("component", {}).get("packageName") == args.package), None)
        if not match:
            sys.exit(f"App {args.package} not found. Run 'apps' to see packages.")
        api(cfg, "POST", "activities/launch", {"intent": match["intent"]}); print(f"Launched {args.package}.")


if __name__ == "__main__":
    main()
