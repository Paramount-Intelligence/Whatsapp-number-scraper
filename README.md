# WhatsApp Web Number Collector

A Python application that connects to WhatsApp Web, imports phone numbers from existing direct conversations, and continuously monitors new incoming messages.

All unique phone numbers are normalized and stored in a CSV file.

The application supports:

- Persistent WhatsApp Web login
- One-time historical direct-chat import
- Continuous new-message monitoring
- Unique phone-number collection
- Duplicate prevention
- CSV storage and export
- Headless browser operation
- Dry-run testing
- Import checkpoint and resume support
- Runtime status and health endpoints
- Local, Docker, and Railway deployment

---

## Application Workflow

### Complete Workflow

```text
Application starts
        ↓
Persistent browser profile loads
        ↓
WhatsApp Web opens
        ↓
Login session checked
        ↓
If not connected:
Show QR code and wait for scan
        ↓
WhatsApp authenticated
        ↓
Check historical import status
        ↓
┌──────────────────────────────────────────────┐
│ Historical import enabled and incomplete?    │
└──────────────────────────────────────────────┘
        ↓ Yes                         ↓ No
Run one-time historical import       Skip historical import
        ↓                              ↓
Scan existing direct chats            │
        ↓                              │
Extract resolvable phone numbers       │
        ↓                              │
Normalize and deduplicate numbers      │
        ↓                              │
Save import checkpoints                │
        ↓                              │
Mark import completed                  │
        └──────────────┬───────────────┘
                       ↓
Build fresh monitoring baseline
                       ↓
Wait through startup grace period
                       ↓
Start continuous monitoring
                       ↓
Check top chat every few seconds
                       ↓
Detect new incoming direct message
                       ↓
Ignore groups, outgoing messages,
channels and unsupported chats
                       ↓
Extract sender phone number
                       ↓
Normalize number
                       ↓
Check existing CSV
                       ↓
Save only if number is new
                       ↓
Continue monitoring