# Enrutamiento por dueño de buzón (AS-Front -> FreeSWITCH)

| Método | R-URI | P-Served-User (ISC) | X-Mailbox-Owner | Réplica FS | O1 |
|---|---|---|---|---|---|
| INVITE | `sip:0100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100001 | 0010100001 | 172.32.0.15 | PASS |
| INVITE | `sip:0100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100001 | 0010100001 | 172.32.0.15 | PASS |
| INVITE | `sip:0100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100001 | 0010100001 | 172.32.0.15 | PASS |
| INVITE | `sip:0010100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100002 | 0010100002 | 172.32.0.15 | PASS |
| SUBSCRIBE | `sip:0010100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100002 | 0010100002 | 172.32.0.15 | PASS |
| INVITE | `sip:0100004@ims.mnc001.mcc001.3gppnetwork.org` | 0010100002 | 0010100002 | 172.32.0.15 | PASS |

- **O1** dueño = P-Served-User: PASS (6/6)
- **O2** afinidad dueño -> réplica: PASS
  - 0010100001 -> 172.32.0.15
  - 0010100002 -> 172.32.0.15
- Réplicas de FreeSWITCH usadas: 1
