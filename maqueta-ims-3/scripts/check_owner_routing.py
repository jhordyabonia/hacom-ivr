#!/usr/bin/env python3
"""check_owner_routing.py — verifica en un pcap el enrutamiento por dueño de buzón.

Para cada INVITE/SUBSCRIBE del tramo ISC (S-CSCF -> AS-Front) busca su reenvío
AS-Front -> FreeSWITCH y comprueba:
  O1  X-Mailbox-Owner presente y = P-Served-User (RFC 5502) del ISC.
  O2  Afinidad: todas las peticiones de un mismo dueño van a la MISMA réplica
      de FreeSWITCH (dispatcher alg 7 sobre $var(owner)).
Uso: check_owner_routing.py <sip_only.pcap> [--nodes nodes.json]  (rc 0 = OK)
"""
import argparse, json, re, subprocess, sys
from collections import defaultdict

DEFAULT = {"172.32.0.7": "S-CSCF", "172.32.0.16": "AS-Front", "172.32.0.15": "FreeSWITCH"}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pcap"); ap.add_argument("--nodes")
    a = ap.parse_args()
    nodes = json.load(open(a.nodes)) if a.nodes else DEFAULT
    with open(a.pcap, "rb") as f:
        raw = subprocess.run(
            ["tshark", "-r", "-", "-Y", 'sip.Method=="INVITE" || sip.Method=="SUBSCRIBE"',
             "-T", "fields", "-E", "separator=\x1f", "-e", "ip.src", "-e", "ip.dst",
             "-e", "sip.Request-Line", "-e", "sip.Call-ID", "-e", "sip.msg_hdr"],
            stdin=f, capture_output=True, text=True, check=True).stdout
    isc, fs, seen = {}, {}, set()
    for line in raw.splitlines():
        src, dst, rl, cid, hdr = (line.split("\x1f") + [""] * 5)[:5]
        rs, rd = nodes.get(src), nodes.get(dst)
        key = (rs, rd, cid, rl.split()[0] if rl else "")
        if key in seen:
            continue
        seen.add(key)
        if rs == "S-CSCF" and rd == "AS-Front":
            m = re.search(r"P-Served-User: <?(?:sip|tel):\+?(\d+)", hdr)
            isc[cid] = (rl.split()[0], rl.split()[1], m.group(1) if m else None)
        elif rs == "AS-Front" and rd == "FreeSWITCH":
            m = re.search(r"X-Mailbox-Owner: (\d+)", hdr)
            fs[cid] = (m.group(1) if m else None, dst)
    rows, bad, by_owner = [], [], defaultdict(set)
    for cid, (meth, ruri, psu) in isc.items():
        owner, dst = fs.get(cid, (None, None))
        ok = owner is not None and owner == psu
        if not ok:
            bad.append(cid)
        if owner:
            by_owner[owner].add(dst)
        rows.append(f"| {meth} | `{ruri.split(';')[0]}` | {psu or '-'} | {owner or '-'} | {dst or '-'} | {'PASS' if ok else 'FAIL'} |")
    split = {o: sorted(d) for o, d in by_owner.items() if len(d) > 1}
    print("# Enrutamiento por dueño de buzón (AS-Front -> FreeSWITCH)\n")
    print("| Método | R-URI | P-Served-User (ISC) | X-Mailbox-Owner | Réplica FS | O1 |")
    print("|---|---|---|---|---|---|")
    print("\n".join(rows))
    print(f"\n- **O1** dueño = P-Served-User: {'PASS' if not bad else 'FAIL'} ({len(isc) - len(bad)}/{len(isc)})")
    print(f"- **O2** afinidad dueño -> réplica: {'PASS' if not split else 'FAIL ' + str(split)}")
    for o, d in sorted(by_owner.items()):
        print(f"  - {o} -> {', '.join(sorted(d))}")
    print(f"- Réplicas de FreeSWITCH usadas: {len({x for d in by_owner.values() for x in d})}")
    return 1 if (bad or split or not isc) else 0

if __name__ == "__main__":
    sys.exit(main())
