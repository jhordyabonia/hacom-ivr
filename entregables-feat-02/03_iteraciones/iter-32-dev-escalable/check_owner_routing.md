# Enrutamiento por dueño de buzón (AS-Front -> FreeSWITCH)

| Método | R-URI | P-Served-User (ISC) | X-Mailbox-Owner | Réplica FS | O1 |
|---|---|---|---|---|---|
| INVITE | `sip:0100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100001 | 0010100001 | 172.32.0.237 | PASS |
| INVITE | `sip:0100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100001 | 0010100001 | 172.32.0.237 | PASS |
| INVITE | `sip:0100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100001 | 0010100001 | 172.32.0.237 | PASS |
| INVITE | `sip:0010100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100002 | 0010100002 | 172.32.0.236 | PASS |
| SUBSCRIBE | `sip:0010100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100002 | 0010100002 | 172.32.0.236 | PASS |
| INVITE | `sip:0100004@ims.mnc001.mcc001.3gppnetwork.org` | 0010100002 | 0010100002 | 172.32.0.236 | PASS |
| INVITE | `sip:0100002@ims.mnc001.mcc001.3gppnetwork.org` | 0010100001 | 0010100001 | 172.32.0.237 | PASS |

- **O1** dueño = P-Served-User: PASS (7/7)
- **O2** afinidad dueño -> réplica: PASS
  - 0010100001 -> 172.32.0.237
  - 0010100002 -> 172.32.0.236
- Réplicas de FreeSWITCH usadas: 2
