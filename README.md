# AI-Bridge Coordinator

สะพานเชื่อมระหว่าง **โน้ต Obsidian / โฟลเดอร์ที่ซิงก์** กับ **AI ฟรีของภาครัฐ (AiPASS)**
และสั่งงานตัวทำ (builder เช่น OpenCode) บนคอมพิวเตอร์ของคุณแบบอัตโนมัติ — ตั้งแต่
รับใบงาน คัดกรองความลับ แยก git worktree ต่องาน รันขนานหลายเลน ตรวจผลด้วยเทสต์จริง
ไปจนถึงเก็บ patch กลับเป็นหลักฐาน

โปรเจกต์นี้เป็น **ต้นแบบสะอาด** ไม่มีรหัสจริง ไม่มีอีเมล ไม่มีรหัสโฟลเดอร์
Google Drive และไม่มีพาธเครื่องส่วนตัว — ทุกค่าที่เป็นความลับถูกแทนด้วย
ค่าตัวอย่างที่คุณแก้เองใน `config.yaml`

![AI-Bridge Coordinator — ปกโปรเจกต์](assets/media/facebook-cover-banner.png)

## องค์ประกอบระบบ

ระบบแบ่งเป็นสองฝั่งที่ทำงานคู่กันผ่านคลังโน้ต Obsidian:

**ฝั่งสั่งงานบนคลาวด์ — AiPASS** อ่านบริบทโน้ต วางแผน และออกใบงาน

![AiPASS](assets/media/aipass-logo.jpg)

**ฝั่งลงมือที่คอมบ้าน — OpenCode** รับใบงานไปแก้ไฟล์ เขียนโค้ด และรันเทสต์จริง

![OpenCode](assets/media/opencode-logo.png)

ภาพรวมการไหลของงานทั้งระบบ:

![AI-Bridge ภาพรวมการทำงาน](assets/media/ai-bridge-cartoon-3d.jpg)

## ภาพรวมการทำงาน

```
Obsidian note ──► inbox ──► คัดกรองความลับ ──► จ่ายงานอัตโนมัติ
                                                   │
                          ┌────────────────────────┴───────────────────────┐
                          ▼ (ปกติ)                                          ▼ (ติดรหัสผ่าน/แคปชา)
            working/<id> + git worktree (รันขนาน ≤ max_lanes)          auth-queue (HUMAN_AUTH_ONLY)
                          │
                          ▼
               ตรวจหลักฐาน + verify_command (pytest)
                          ▼
                    outbox ──► กลับเข้า Obsidian / Google Drive
```

1. **จดโน้ต / ออกใบงาน** — AiPASS หรือคุณเองเขียนใบงาน `.md` ลง `inbox/`
   (โฟลเดอร์ในเครื่อง หรือโฟลเดอร์ที่ Google Drive for Desktop ซิงก์ไว้)
2. **รอไฟล์นิ่ง** — ไฟล์ที่ยังซิงก์ไม่เสร็จ (อายุน้อยกว่า `min_age_seconds`) จะยังไม่ถูกหยิบ
3. **คัดกรองงาน** — สแกนเนื้อหาและชื่อไฟล์หาข้อมูลลับและคำสั่งอันตราย
   ถ้าพบอีเมล โทเค็น รหัสโฟลเดอร์ Drive พาธส่วนตัว รหัสผ่าน/IP ภายใน หรือคำสั่ง
   ทำลายไฟล์ (`rm -rf`, `del /f`, `drop table` ฯลฯ) จะถูกย้ายไป `done/*.rejected.md`
   (เป็นด่านดักเบื้องต้น ไม่ใช่ sandbox — ดูหัวข้อความปลอดภัย)
4. **ดัก HUMAN_AUTH_ONLY** — งานที่ต้องล็อกอิน/แคปชาไปรอใน `auth-queue/`
   (เลือกได้ว่าดักจากคำค้นหรือจากป้าย `HUMAN_AUTH_ONLY` ในใบงาน)
5. **รับงานเข้าเลน** — ใบงานถูกย้ายจาก `inbox/` ไป `working/<run-id>/task.md` ทันที
   (ชื่อซ้ำได้ `-1`, `-2` ไม่ทับของเก่า) ถ้าตั้ง `project_repo` จะสร้าง
   `git worktree` + branch `bridge/<run-id>` แยกต่องาน คลังหลักไม่ถูกแตะ
6. **รันขนาน** — รัน `worker_command` หลายเลนพร้อมกัน จำนวนเลนขยายตาม RAM ว่างจริง
   (วัดได้บน macOS / Linux / Windows) และไม่เกิน `max_lanes` งานใหม่ที่เข้ามาระหว่างรัน
   ถูกหยิบทันทีที่มีเลนว่าง งานที่เกิน `round_minutes` ถูกฆ่าทั้ง process group
7. **ตรวจหลักฐาน 0 โทเค็น** — ต้องมีไฟล์ใน outbox ของเลน หรือมีการแก้ไขใน worktree
   (ระบบเขียน `changes.patch` ให้เอง) แล้วรัน `verify_command` (เช่น pytest) ต้องผ่าน
8. **เก็บผล** — คัดลอกผลไป `outbox/<run-id>/` และสำเนาใบงานไป
   `done/<ชื่อ>.<สถานะ>.md` (`done`, `verify-failed`, `no-evidence`, `timeout`, `failed`)
   พร้อมบันทึกสรุปต่อท้าย `bridge.log.jsonl`

## ตัวอย่างการใช้งานจริง

ภาพจากงานจริง — งานย่อยรันบน Paseo ผ่านสะพาน AiPASS แล้วผลกลับเข้าคลัง
(ภาพต้นฉบับความละเอียดสูง · ไม่มีรหัสผ่าน/คีย์ในภาพ · ชื่อเครื่องและพาธที่ปรากฏถูกตัดให้สั้นโดยระบบ)

**ตั้งค่าตัวทำบนมือถือ** — Paseo แสดงโมเดล, ระดับThinking, โหมด Build และสวิตช์ Auto Accept

![Paseo agent settings](assets/media/paseo-agent-settings.webp)

**งานย่อยหลายเลน** — แต่ละงานย่อยมี workspace/แท็บของตัวเอง ตรวจสถานะได้จากมือถือ

![Paseo workspace tabs](assets/media/paseo-workspace-tabs.webp)

**ใช้งานจริงบนแท็บเล็ต** — สั่ง AiPASS ทำงานแล้วดูผลผ่านเบราว์เซอร์

![Tablet with AiPASS](assets/media/tablet-aipass-demo.webp)

**พรีวิวการทำงาน — ช่วงกดอนุมัติและยืนยันใบงานจริง (ย่อจากคลิปจริง)**

![AI-Bridge demo preview](assets/media/ai-bridge-demo-preview.gif)

▶️ [ดูคลิปเต็มความชัดสูง (MP4)](assets/media/VID_20261203_060914_879.mp4)

## สถาปัตยกรรมดัชนีค้นความเร็วสูง (~0.08 วินาที)

![SQLite Hybrid Search — แบนเนอร์สถาปัตยกรรมดัชนีค้นความเร็วสูง](assets/media/sqlite-hybrid-search-banner.jpg)

ตัวเลขจริงก่อนและหลังเปลี่ยนมาใช้ SQLite Hybrid RRF:

| ตัวชี้วัด | ก่อนมีดัชนี | หลังมี SQLite Hybrid RRF |
| --- | --- | --- |
| ความเร็วในการค้น | 45 วินาที | **0.08 วินาที** (เร็วขึ้น ~400 เท่า) |
| โทเค็นบริบทของตัวทำ | 190,000 โทเค็น | **1,361 โทเค็น** (ประหยัด 99%) |
| โทเค็นของการค้นด่วน | — | **0 โทเค็น** |
| คิวงาน 4 เลนบน SQLite WAL | — | **นิ่ง 100%** |

คลังโน้ตส่วนตัวที่มีหลักพันบรรทัดถูกค้นเกือบทุกครั้งที่ตัวสั่งงาน (AiPASS)
ต้องหาบริบทก่อนออกใบงาน ความเร็วในการค้นจึงกลายเป็นคอขวดจริง ไม่ใช่ของเล่น
โมดูล `scripts/vault_search.py` จึงเลือก **Local-First: SQLite FTS5 + Trigram +
Reciprocal Rank Fusion (RRF)** ที่ทำงานในเครื่อง ใช้เฉพาะ standard library
(`sqlite3`) ไม่ต้องเรียกเน็ต ไม่ต้องโหลดโมเดล และค้นจบในระดับ ~0.08 วินาที

### ทำงานอย่างไร — 3 ช่องทางรวมคะแนนด้วย RRF

| ช่อง | กลไก | เก่งเรื่อง |
| --- | --- | --- |
| 1. Exact | FTS5 `unicode61` + `bm25` แล้ว fallback `LIKE` | คำตรงตัว อังกฤษ/ตัวเลข |
| 2. Fuzzy title | `difflib` เทียบชื่อไฟล์/หัวข้อ + bigram/4-gram | สะกดผิดนิดหน่อย พิมพ์ตัดคำ |
| 3. Synonyms | ขยายคำพ้องไทย/อังกฤษ | "พอร์ต" ↔ "portfolio", "ใบงาน" ↔ "aipass" |

ทั้งสามช่องถูกหลอมด้วย RRF: `score = Σ weight / (k + rank)` (`k = 60`,
น้ำหนัก 1.00 / 0.85 / 0.75) จุดแข็งคือ **ไม่ต้องปรับสเกลคะแนนข้ามช่อง** ให้ยุ่งยาก
เพราะ RRF ดูแค่ "อันดับ" ไม่ใช่ค่าดิบ จึงรวมผลจากคนละโมเดลได้อย่างเสถียร

Trigram คือกุญแจของการค้นภาษาไทย: ภาษาไทยไม่มีช่องว่างระหว่างคำ
tokenizer แบบ `unicode61` จึงตัดคำไม่ได้ แต่ trigram index ค้นแบบ substring
3 ตัวอักษรต่อกันได้ ทำให้ "พอร์ตการลงทุน" ถูกพบแม้พิมพ์แค่ "พอร์ต" โดยไม่ต้องมี
dictionary หรือตัวตัดคำไทยเพิ่ม

### ทำไมไม่แบก Vector DB ระดับองค์กร

| เกณฑ์ | SQLite FTS5 + Trigram + RRF (เลือกใช้) | Vector DB ระดับองค์กร |
| --- | --- | --- |
| RAM ตอนค้น | ไม่กี่ MB (in-process) | โมเดล embedding + index หลาย GB |
| ติดตั้ง | 0 dependency (มีใน Python) | ต้องรันเซิร์ฟเวอร์/คอนเทนเนอร์ |
| เวลาสร้างดัชนี | วินาที (incremental ตาม mtime) | ต้อง embed ใหม่ทั้งคลัง |
| ความเป็นส่วนตัว | ข้อมูลอยู่เครื่อง 100% | มักต้องส่งข้อความออกไป embed |
| คำตรงตัว/ภาษาไทย | แม่นและเร็ว | embed อาจพลาดคำเฉพาะ/ศัพท์เทคนิค |
| ค่าดำเนินการ | ฟรี | ค่า inference + ที่เก็บ + RAM |

บทเรียนจริง: โมเดล embedding ขนาดใหญ่ (`bge-m3` ~7.8 GB) เคยทำให้เครื่อง RAM
น้อยล่ม จึงตั้งเพดานว่าระบบเบื้องหลังต้องอยู่ในกรอบ RAM ต่ำ การแบก Vector DB
เพื่อค้นโน้ตส่วนตัวหลักพันบรรทัดจึง "แพงเกินงาน" — FTS5 + trigram + RRF ให้ผล
ที่ต้องการด้วยต้นทุนเกือบศูนย์ และยังคงค้นไทยได้ดีกว่าเวกเตอร์ในงานคำตรงตัว

```bash
# สร้าง/อัปเดตดัชนี (incremental) แล้วค้น
python scripts/vault_search.py --index-only --vault .
python scripts/vault_search.py คำค้น --limit 10 --vault .

# คลังที่โครงโฟลเดอร์ไม่เหมือนต้นฉบับ: เลือกโฟลเดอร์เอง และใช้คำพ้องของคุณเอง
python scripts/vault_search.py คำค้น --vault ~/notes --roots Reference,Projects \
  --synonyms my-synonyms.json        # [["แผนงาน","roadmap","plan"], ...]
python scripts/vault_search.py คำค้น --vault ~/notes --roots all --db /tmp/vault.db
```

ตัวเลือกเหล่านี้ตั้งผ่าน env ได้ด้วย: `VAULT_SEARCH_ROOTS`, `VAULT_SEARCH_SYNONYMS`,
`VAULT_SEARCH_DB` ถ้าไม่ระบุ `--roots` และไม่พบโฟลเดอร์มาตรฐาน (`raw/`, `wiki/` ...)
จะ index ทุก `.md` ในคลัง

> **คลังที่อยู่ใน iCloud / Dropbox / OneDrive / Google Drive:** ดัชนี SQLite (WAL)
> ห้ามอยู่ในโฟลเดอร์ที่ซิงก์ เพราะตัวซิงก์คัดลอกไฟล์ `-wal`/`-shm` กลางการเขียนจนฐานพัง
> ระบบจึงย้ายดัชนีไปที่ `~/.cache/vault_search/` ให้อัตโนมัติเมื่อตรวจพบพาธแบบนี้

ทดสอบกับคลัง Obsidian ขนาดราว 300 โน้ต (~35k บรรทัด) บน macOS: สร้างดัชนีครั้งแรก
ไม่ถึง 3 วินาที ค้นแต่ละครั้ง ~0.05 วินาที

## ความต้องการของระบบ

- Python 3.9 ขึ้นไป (ใช้เฉพาะ standard library ไม่ต้องติดตั้งแพ็กเกจเพิ่ม)
- `git` (เฉพาะเมื่อใช้ `project_repo` / worktree)
- ไม่มีโค้ดเรียก Google Drive API — ถ้าจะรับใบงานจาก Drive ให้ใช้ Google Drive for
  Desktop ซิงก์โฟลเดอร์ แล้วชี้ `bridge_root` ไปที่โฟลเดอร์นั้น (ดูหัวข้อด้านล่าง)

## เริ่มใช้งาน

```bash
git clone https://github.com/Naovaf1/ai-bridge-coordinator.git
cd ai-bridge-coordinator
cp config.example.yaml config.yaml
python scripts/ai_bridge_coordinator.py --selftest
python scripts/ai_bridge_coordinator.py --once
```

`--selftest` จะสร้างโฟลเดอร์ชั่วคราว ทดสอบทั้งงานสะอาดและงานที่มีข้อมูลลับ
แล้วยืนยันว่าภาษาไทยและอักขระพิเศษไม่เพี้ยน

## คำสั่งหลัก

| คำสั่ง | ทำอะไร |
| --- | --- |
| `python scripts/ai_bridge_coordinator.py --selftest` | ทดสอบตัวเองแบบไม่แตะข้อมูลจริง |
| `python scripts/ai_bridge_coordinator.py --once` | วนสแกนหนึ่งรอบแล้วจบ |
| `python scripts/ai_bridge_coordinator.py --loop` | วนสแกนต่อเนื่องตาม `poll_seconds` |
| `python scripts/ai_bridge_coordinator.py --init <โฟลเดอร์โปรเจกต์>` | ตั้ง/เปลี่ยนโปรเจกต์: เดาคำสั่ง setup/verify, เช็ก PATH ของ launchd, ลองรันจริง แล้วเขียน config |
| `python scripts/ai_bridge_coordinator.py --status` | ดูภาพรวม: งานที่รอคิว กำลังรัน รอคนทำ รอตรวจ ผลล่าสุด และโฟลเดอร์ของแต่ละอย่างในเครื่อง |
| `python scripts/ai_bridge_coordinator.py --pending` | ดู branch `bridge/*` ที่รอตรวจ |
| `python scripts/ai_bridge_coordinator.py --accept <งาน>` | merge งานเข้าโปรเจกต์ แล้วลบ worktree + branch |
| `python scripts/ai_bridge_coordinator.py --reject <งาน>` | ทิ้งงาน ลบ worktree + branch |
| `python scripts/scan_secrets.py .` | สแกนทั้งโฟลเดอร์ก่อน push ขึ้นสาธารณะ |
| `python scripts/vault_search.py คำค้น --vault .` | ค้นโน้ตด้วย SQLite Hybrid RRF (~0.08 วินาที) |

> `--loop` จะรันค้างจนกว่าคุณจะหยุดเอง ใช้เมื่อตั้งเป็นงานตั้งเวลาเท่านั้น
> ส่วนตัวตรวจงานควรใช้ `--once` หรือ `--selftest` เพื่อไม่ให้มีโปรเซสค้าง

## ใช้กับ OpenCode + git worktree (แนะนำ)

### ตั้งค่าโปรเจกต์ด้วย `--init` (ง่ายที่สุด)

```bash
python3 scripts/ai_bridge_coordinator.py --init ~/code/my-project
```

ใช้ทั้งตอนตั้งค่าครั้งแรกและตอนเปลี่ยนโปรเจกต์ มี 6 ขั้น:

0. (macOS) ถ้ายังไม่มีบริการเบื้องหลังที่รันสะพานด้วย config นี้ จะถามก่อนสร้าง
   `~/Library/LaunchAgents/local.ai-bridge.plist` ให้สะพานรันเองตอนเปิดเครื่องและเปิดใหม่ถ้าล้ม
   ใช้ Python ตัวที่รัน `--init` (พาธที่ไม่เปลี่ยนตอน `brew upgrade`) และ PATH ของเทอร์มินัลนี้
   log อยู่ที่ `~/Library/Logs/ai-bridge.log` ถ้ามีไฟล์นี้อยู่แล้วแต่รัน config อื่น จะไม่ทับ
   และเตือนถ้าโปรเจกต์ config หรือตัวสะพานอยู่ใน Desktop / Documents / Downloads ซึ่งบริการเบื้องหลังอ่านไม่ได้

1. ดูไฟล์ในโปรเจกต์แล้วเสนอ `setup_command` / `verify_command`
   - Wails (`wails.json`): `cd frontend && npm ci ...` และ `(cd frontend && npm run build) && go vet ./... && go test ./...`
   - Go (`go.mod`): `go test ./...`
   - Node (`package.json`): ติดตั้งตาม lockfile (npm / pnpm / yarn) แล้ว `build` และ `test` ถ้ามี script
   - Python: `<python> -m pytest -q -p no:cacheprovider` โดยเลือก Python ตัวแรกใน PATH ของ bridge ที่มี pytest
   - ไม่รู้จัก: ถามคำสั่งเอง หรือส่งมากับ `--verify-cmd "make test"` และ `--setup-cmd "..."`
2. เช็กว่าเครื่องมือในคำสั่ง (และตัวทำใน `worker_command`) หาเจอใน **PATH ของ launchd** ไม่ใช่ PATH
   ของเทอร์มินัล ถ้าไม่เจอแต่เทอร์มินัลเจอ จะเสนอเพิ่มโฟลเดอร์นั้นเข้า plist ให้ (สำรอง plist ไว้ก่อน)
   กันปัญหา verify ตายด้วย exit 127
3. ลองรัน setup แล้ว verify จริงหนึ่งรอบบน worktree สะอาดด้วย environment แบบ launchd แล้วลบทิ้ง
   - exit 126/127 = หาคำสั่งไม่เจอ
   - verify ไม่ผ่านตั้งแต่ยังไม่แก้โค้ด = งานทุกงานจะไม่ผ่าน
   - คำสั่งทิ้งไฟล์ที่ไม่ได้อยู่ใน `.gitignore` = ทุกงานจะ merge ไฟล์พวกนั้นเข้าไปด้วย ให้แก้ `.gitignore` ก่อน
4. เตือนเรื่องที่ควรรู้ เช่น โปรเจกต์มีไฟล์ยังไม่ commit, auto-accept จะหยุดเพราะอยู่คนละ branch,
   โปรเจกต์เดิมยังมีงานรอตรวจ
5. ถามก่อนเขียน `project_repo`, `setup_command`, `verify_command` ลง `config.yaml` (แก้เฉพาะ 3 บรรทัดนี้
   บรรทัดอื่นและคอมเมนต์อยู่ครบ สำรองของเดิมเป็น `config.backup-<เวลา>.yaml`) ถ้าลองรันไม่ผ่าน จะถามย้ำ
6. ถามก่อนรีสตาร์ต launchd job ถ้ามีงานรันอยู่จะไม่รีสตาร์ต แต่บอกคำสั่งให้รันเองทีหลัง
   (ถ้าเพิ่งสร้าง LaunchAgent ในขั้น 0 จะเปิดสะพานให้เลย)

ไม่ได้รันในเทอร์มินัล (เช่นสั่งจากสคริปต์) = รายงานอย่างเดียว ไม่แก้อะไร ใส่ `--yes` ถ้าจะให้ทำทุกข้อเลย
(`--yes` จะไม่เขียน config ถ้าการลองรันไม่ผ่าน)

### ตั้งค่าเอง

```yaml
project_repo: ~/code/my-project
verify_command: python -m pytest -q
max_lanes: 4
human_auth: marker
worker_command: /opt/homebrew/bin/opencode run --model {model} --auto --archived --title {task_id} -f {task_file} "Complete the task in the attached file. Edit files only inside the current directory. Do not commit, push, or delete branches."
model: opencode/deepseek-v4.1-flash-free
```

- ทุกงานได้ worktree ที่ `working/<run-id>/repo` บน branch `bridge/<run-id>` จาก `worktree_base`
- **งานที่แก้ไฟล์เดียวกันไม่รันพร้อมกัน (`overlap_guard`, เปิดเป็นค่าเริ่มต้น):** สะพานอ่านรายการใต้หัวข้อ
  `## Relevant files` ของใบงาน ถ้าใบงานใหม่มีไฟล์ซ้ำกับงานที่กำลังรัน (โฟลเดอร์หรือ glob เช่น `src/auth/**`
  นับว่าครอบไฟล์ข้างใน) จะรอใน inbox จนงานนั้นจบ งานอื่นที่ไม่ซ้ำรันขนานตามปกติ `STATUS.md` บอกว่ารองานไหน
  ใบงานที่ไม่มีรายการไฟล์ไม่ถูกจำกัด เหตุผล: สองเอเจนต์แก้โค้ดส่วนเดียวกันพร้อมกันสำเร็จน้อยลงราว 30%
  และ merge มักชนกัน ถ้าเปิด auto-accept งานที่สองจะเริ่มจากผลของงานแรกที่ merge แล้ว ปิดได้ด้วย `overlap_guard: false`
- ตัวทำรันใน worktree นั้น (`{repo_dir}`) — ไม่ต้องใส่ `-w` ให้ OpenCode
- ถ้าตั้ง `setup_command` ไว้ ระบบรันใน worktree ก่อนตัวทำเริ่ม ครั้งเดียวต่องาน (เช่น
  `cd frontend && npm ci` เพราะ worktree ใหม่ไม่มี `node_modules`) ถ้าไม่ผ่าน งานจบเป็น `error`
  ไม่เรียกตัวทำ และท้าย `setup.log` ถูกส่งกลับในผลลัพธ์ ไฟล์ที่ setup สร้างควรอยู่ใน `.gitignore`
- เสร็จแล้วระบบเขียน `outbox/<run-id>/changes.patch` (รวมไฟล์ใหม่ ไม่รวม `__pycache__`
  / `node_modules`) และ `git-status.txt` แล้วรัน `verify_command` ใน worktree
- ถ้า verify ไม่ผ่านและตั้ง `max_retries` ไว้ (เช่น `2`) ระบบส่งท้าย `verify.log` กลับให้ตัวทำแก้งานเดิมต่อ
  ใน worktree เดิม วนจนผ่านหรือครบจำนวนรอบ (log รอบที่ไม่ผ่านเก็บเป็น `verify-attempt-<n>.log`
  ค่าที่ดูเหมือนความลับในบันทึกถูกปิดบังก่อนส่ง) ค่าเริ่มต้นคือ `0` ไม่ลองซ้ำ
- งานที่ผ่าน (`done`) ถูก commit ลง branch `bridge/<run-id>` ให้อัตโนมัติ (commit ในเครื่อง
  ไม่ push ตัวทำยังห้าม commit เอง) ปิดได้ด้วย `commit_on_done: false`
- ระบบไม่ลบ worktree หรือ branch เอง จนกว่าคุณสั่งตรวจรับ:

  ```bash
  python3 scripts/ai_bridge_coordinator.py --pending          # ดูงานที่รอตรวจ
  python3 scripts/ai_bridge_coordinator.py --accept fix-add   # merge เข้า branch ปัจจุบัน แล้วลบ worktree + branch
  python3 scripts/ai_bridge_coordinator.py --reject fix-add   # ทิ้งงาน ลบ worktree + branch
  ```

  `--accept` รับเฉพาะงานสถานะ `done` (งานอื่นต้องเติม `--force`) ไม่ยอมทำงานถ้าคลังหลักมีไฟล์แก้ค้าง และถ้า merge ชน จะยกเลิกทั้งหมด
  ปล่อย branch ไว้ให้แก้เอง งานรุ่นเก่าที่ยังไม่ถูก commit จะถูก commit ให้ก่อน merge
- ใช้พาธเต็มของ `opencode` เพราะคำสั่งรันผ่าน `/bin/sh` จึงไม่เห็น alias ใน `.zshrc`

ทดสอบจริง (OpenCode 2.4.5 + `deepseek-v4.1-flash-free`): ใบงานภาษาไทย "แก้บั๊ก add ให้เทสต์ผ่าน"
จบใน 12 วินาที ได้ patch ที่ถูกต้อง pytest ผ่าน และ branch `main` ไม่ถูกแตะ

### ใช้ Antigravity CLI (`agy`) เป็นตัวทำแทน OpenCode

```yaml
worker_command: /full/path/to/ai-bridge-coordinator/scripts/agy_worker.sh {task_file} {model}
model: gemini-4-hydrogen-high   # ดูรายชื่อด้วย `agy models`
```

- `scripts/agy_worker.sh` ส่งเนื้อใบงานให้ `agy -p` (โหมด headless) ในโฟลเดอร์ worktree ของงาน
  ใช้ `--mode auto` และ `--print-timeout 20m` ปรับได้ด้วย env `AGY_MODE` / `AGY_TIMEOUT`
  ถ้าหา `agy` ไม่เจอ ให้ตั้ง env `AGY` เป็นพาธเต็ม
- โหมด headless ของ `agy` ถามก่อนรันคำสั่ง shell ไม่ได้ จึงปฏิเสธทุกคำสั่งที่ไม่มีกฎอนุญาตแบบเงียบ ๆ
  (มักจบโดยไม่แก้ไฟล์ สะพานขึ้น `no-evidence`) สคริปต์จึงส่งกฎเฉพาะรอบนั้นให้ ไม่แตะ settings.json ของคุณ:
  อนุญาตคำสั่ง build/test ทั่วไป (`go`, `npm`, `npx`, `python`, `pytest`, `make`, `cargo` ...) และคำสั่งอ่านอย่างเดียว
  ห้าม `git commit/push/reset/checkout/branch ...`, `rm -r`, `sudo`, `curl`, `wget`, `ssh`
  ถ้าโปรเจกต์ใช้คำสั่งอื่น ให้เพิ่มทาง env เช่น
  `worker_command: env AGY_ALLOW="command(./gradlew);command(mvn)" /full/path/.../agy_worker.sh {task_file} {model}`
- **เงื่อนไขการใช้ (Antigravity Terms ข้อ 6):** อนุญาตให้รัน `agy` ตัวจริงที่ไม่ได้ดัดแปลงแบบ headless
  และให้โปรแกรมอื่นเรียกเป็น tool/subagent ได้ ห้ามเอา OAuth token ของ Antigravity ไปใช้ในโปรแกรมอื่น
  ห้ามใช้มันเป็น proxy ของโมเดล และห้ามแชร์สิทธิ์ให้หลายคน ทำผิดแล้วโดนระงับเฉพาะ Antigravity
  ใช้โควตาบัญชีของคุณเอง (`agy usage` ดูที่เหลือ)
- **ถ้ารันสะพานผ่าน launchd:** ตอนเริ่ม `agy` อ่าน skill ทุกตัวใน `~/.gemini/config/skills` ถ้ามี skill
  ที่เป็นลิงก์ไปโฟลเดอร์ Desktop / Documents / Downloads, iCloud หรือ Google Drive macOS จะไม่ให้บริการเบื้องหลังอ่าน
  และ `agy` ค้างจนหมดเวลา (ไม่สน `--print-timeout` สะพานต้องฆ่าทิ้ง) ทั้งที่รันจากเทอร์มินัลได้ปกติ
  เช็กด้วย `ls -l ~/.gemini/config/skills` แล้วย้าย skill พวกนั้นไปไว้ที่อื่น เช่น `~/.agents/skills`
- **ตัวทำสำรอง:** ตั้ง `fallback_worker_command` (และ `fallback_model`) เป็น OpenCode ไว้ได้ ถ้าตัวทำหลัก
  ทำงานไม่ได้เลย (exit ไม่เป็น 0 หรือไม่แก้อะไร) สะพานล้าง worktree แล้วให้ตัวทำสำรองเริ่มงานนั้นใหม่
  `agy_worker.sh` เช็ก `agy usage` ก่อนรัน ถ้าโควตาของกลุ่มโมเดลนั้นเหลือ 0% จะหยุดทันที (exit 75)
  ไม่เสียเวลารอ งานจากตัวทำสำรองไม่ถูก auto-accept (รอคุณตรวจ) เว้นแต่ตั้ง `fallback_auto_accept: true`
  สรุปผล, `STATUS.md` และแจ้งเตือน (ไม่เกินชั่วโมงละครั้ง) บอกว่าใช้ตัวทำสำรอง
  ```yaml
  fallback_worker_command: "/opt/homebrew/bin/opencode run --model {model} --auto --archived --title {task_id} -f {task_file} \"Complete the task in the attached file. Edit files only inside the current directory. Do not commit, push, or delete branches.\""
  fallback_model: opencode/deepseek-v4.1-flash-free
  ```
- เทียบกับ OpenCode ในงานเดียวกัน (ทดสอบ 2026-12-06, `slugify` ที่มีเงื่อนไขขอบ): ทั้งคู่ผ่าน verify รอบแรก
  แต่โค้ดของ OpenCode + DeepSeek V4.1 Flash ผิด 185 จาก 3,000 กรณีสุ่ม (เทสต์ที่มันเขียนเองไม่ครอบ)
  ส่วน `gemini-4-hydrogen-high` ไม่ผิดเลย ใช้ 45 วินาที กินโควตา 5 ชั่วโมงราว 1%

## รับใบงานจาก Google Drive

ไม่ต้องเขียนโค้ด OAuth: ติดตั้ง Google Drive for Desktop แล้วตั้ง

```yaml
bridge_root: ~/Library/CloudStorage/GoogleDrive-<บัญชี>/My Drive/AI-Bridge
min_age_seconds: 10
```

AiPASS (ผ่าน Google Drive connector) เขียนใบงานลง `AI-Bridge/inbox/` บนคลาวด์ ไฟล์ซิงก์ลงเครื่อง
แล้วสะพานหยิบไปรันเมื่อไฟล์นิ่งครบ `min_age_seconds` ผลใน `outbox/` ก็ซิงก์กลับขึ้น Drive
ให้เปิดดูจากมือถือได้

ถ้าใช้ `project_repo` อย่าให้ worktree อยู่ใน Drive (git + ตัวซิงก์ชนกัน) ให้ตั้ง `working_dir`
เป็นพาธ absolute นอก Drive เช่น `working_dir: ~/ai-bridge-work` — เมื่อเป็นพาธ absolute
โฟลเดอร์เลนจะอยู่ที่นั่นแทน `bridge_root/working`

## ใช้ Gemini บนเว็บ (บัญชี Google Workspace) เป็นสมองวางแผน

Gemini บนเว็บด้วยบัญชี Workspace สร้างไฟล์ markdown แล้ว export ไป Drive ได้ แต่ไฟล์จะไปอยู่
หน้าแรก My Drive เสมอ (เลือกโฟลเดอร์ไม่ได้) จึงตั้งให้สะพานดึงไฟล์จากตรงนั้น:

```yaml
bridge_root: ~/Library/CloudStorage/GoogleDrive-<บัญชี>/My Drive/AI-Bridge
extra_inbox: ~/Library/CloudStorage/GoogleDrive-<บัญชี>/My Drive
extra_inbox_prefix: bridge-
```

- ให้ Gemini ตั้งชื่อใบงานเป็น `bridge-<ชื่องาน>.md` แล้ว export ไป Google Drive
- สะพานย้ายไฟล์ที่นิ่งครบ `min_age_seconds` เข้า `inbox/` และตัด prefix ออก
  (`bridge-fix-add.md` → `inbox/fix-add.md`) ไฟล์อื่นในหน้าแรก My Drive ไม่ถูกแตะ
- ขากลับ Gemini อ่าน `AI-Bridge/done/` และ `outbox/` ใน Drive ได้เอง ไม่ต้อง copy patch ไปวาง
- ใช้คำสั่งใน `skills/aipass-planner/SKILL.md` เป็น instructions ของ Gem ได้

ทดสอบจริงแล้ว: ไฟล์ที่ Gemini export ออกมาเป็น UTF-8 text `.md` ภาษาไทยไม่เพี้ยน

> `scan_secrets.py` สแกนเฉพาะไฟล์ที่ git จะ publish (ข้ามไฟล์ใน `.gitignore`) จึงไม่ฟ้อง
> `config.yaml` ที่มีอีเมลอยู่ในพาธ Google Drive

## ส่งใบงานจาก AiPASS / Gemini Enterprise ด้วย Chrome extension

AiPASS (Gemini Enterprise ที่ `vertexaisearch.cloud.google`) export ไฟล์ไป Drive ไม่ได้
(แต่อ่าน Drive ผ่าน Google Drive connector ได้ ดู [`STATUS.md`](#ให้-aipass-อ่านสถานะเองจาก-google-drive-statusmd))
โฟลเดอร์ `extension/` เป็น Chrome extension ที่เพิ่มปุ่ม **ส่งเข้า AI-Bridge** ใต้บล็อกใบงาน
กดแล้วไฟล์ถูกบันทึกเป็น `~/Downloads/ai-bridge/bridge-<ชื่องาน>.md` แล้วสะพานหยิบไปทำ

ติดตั้ง (ครั้งเดียว):

1. เปิด `chrome://extensions` แล้วเปิด **Developer mode** (มุมขวาบน)
2. กด **Load unpacked** แล้วเลือกโฟลเดอร์ `extension/` ของ repo นี้
3. เพิ่มโฟลเดอร์ดาวน์โหลดเข้า `extra_inbox` ใน `config.yaml` (คั่นด้วย `|`):

   ```yaml
   extra_inbox: ~/Library/CloudStorage/GoogleDrive-<บัญชี>/My Drive | ~/Downloads/ai-bridge
   ```

4. เปิด `chrome://settings/downloads` แล้วตรวจสองอย่าง
   - **Location** ต้องเป็น `~/Downloads` ถ้าเป็นโฟลเดอร์อื่น ไฟล์จะไปอยู่ `<โฟลเดอร์นั้น>/ai-bridge/`
     ให้แก้ `extra_inbox` ตาม
   - ปิด **Ask where to save each file before downloading** ไม่อย่างนั้นอาจมีหน้าต่างถามทุกครั้ง

ใช้งาน:

- **ปุ่มใต้บล็อก:** ปุ่มจะขึ้นเฉพาะบล็อกโค้ดที่มีหัวข้อ `## Goal` / `## Acceptance criteria`
  (หรือ `## เป้าหมาย` / `## เกณฑ์ผ่าน`) ระหว่างที่ AiPASS ยังพิมพ์อยู่ ปุ่มจะเป็นสีเทา "รอ AiPASS พิมพ์จบ..."
  พอข้อความนิ่ง 3 วินาทีจึงกดได้ คลิกเดียวส่งเลย ชื่องานเอามาจากบรรทัด `File: bridge-<ชื่อ>.md`
  ที่ AiPASS เขียนไว้เหนือบล็อก (ถ้าไม่มีก็ใช้หัวข้อ `#`) Shift-คลิก = ตั้งชื่อเอง
  ถ้ากดซ้ำบล็อกที่ส่งไปแล้ว จะถามยืนยันก่อน
- **คลิกขวา:** เลือกข้อความใบงานแล้วคลิกขวา **ส่งเข้า AI-Bridge** ใช้ได้ทุกเว็บ
  เป็นทางสำรองเมื่อหน้าเว็บเปลี่ยนจนปุ่มไม่ขึ้น หรือใบงานไม่ได้อยู่ในบล็อกโค้ด
  (ถ้าเลือกจากข้อความที่ render แล้ว เครื่องหมาย `#` จะหายไป แต่ OpenCode ยังอ่านใบงานได้)
- **ปุ่มดึงผล AI-Bridge (ลูปนอก):** ปุ่มลอยมุมขวาล่างของหน้า AiPASS / Gemini กดแล้ว extension
  อ่านสรุปผลงานที่จบใหม่จากสะพาน (`http://127.0.0.1:8765/results`) แล้ววางลงช่องแชต
  และคัดลอกไว้ใน clipboard ด้วย **ไม่กดส่งให้** คุณอ่านก่อนแล้วกดส่งเอง จากนั้น Skill
  จะสรุปเป็นภาษาไทยและออกใบงานถัดไป (หรือ `-v2` สำหรับงานที่ไม่ผ่าน)
  - ต้องตั้ง `results_port: 8765` ใน `config.yaml` แล้วรีสตาร์ทสะพาน
  - กดครั้งต่อไปได้เฉพาะผลที่ยังไม่เคยดึง ถ้าอยากดึงซ้ำ (24 ชั่วโมงล่าสุด) ให้ Shift-คลิก
    ครั้งแรกของ browser ใหม่ดึงย้อนหลังแค่ `results_first_hours` (ค่าเริ่มต้น 6 ชั่วโมง)
    และแสดงเฉพาะงานของ `project_repo` ปัจจุบัน
  - สรุปมีสถานะ, จำนวนรอบที่ลอง, ไฟล์ที่แก้, diff (งานที่ผ่าน) หรือท้ายผลเทสต์ (งานที่ไม่ผ่าน)
    ค่าที่ดูเหมือนความลับถูกปิดเป็น `[redacted:...]` และ path ในเครื่องถูกย่อเป็น `~`
  - พอร์ตนี้ฟังเฉพาะ `127.0.0.1` อ่านอย่างเดียว ต้องมี header `X-AI-Bridge: 1` และไม่ตอบ CORS
    เว็บอื่นที่เปิดใน browser จึงอ่านผลไม่ได้ อ่านได้เฉพาะ extension นี้
  - ดูข้อความเดียวกันในเทอร์มินัลได้ด้วย `python3 scripts/ai_bridge_coordinator.py --results`
  - extension เช็กผลใหม่เองทุก 20 วินาทีเมื่อเปิดแท็บอยู่ ถ้ามีจะขึ้น "มีผลใหม่ N งาน" บนปุ่ม
    ถ้าตั้ง `results_auto_paste: true` จะวางลงช่องแชตให้เองเมื่อช่องว่าง (ไม่ทับที่คุณพิมพ์ ไม่กดส่ง)

### ให้ AiPASS อ่านสถานะเองจาก Google Drive (`STATUS.md`)

สะพานเขียนไฟล์ `AI-Bridge/STATUS.md` ไว้ใน `bridge_root` ให้ใหม่ทุกครั้งที่มีอะไรเปลี่ยน
(งานเข้าคิว เริ่มรัน จบ ถูก merge หรือ `--accept` / `--reject`) ถ้าไม่มีอะไรเปลี่ยนจะไม่เขียนซ้ำ
Drive จึงไม่ต้องอัปโหลดทุก 20 วินาที ในไฟล์มี:

- ชื่อโปรเจกต์, `setup_command`, `verify_command`, จำนวนรอบที่ลองซ้ำ และโหมด auto-accept
  AiPASS จึงรู้ว่าสะพานตรวจงานด้วยคำสั่งอะไร ไม่ต้องเดาคำสั่งเทสต์เอง
- งานที่กำลังรัน รอคิว รอคนทำ และรอตรวจ
- ผลล่าสุด (`status_hours` ชั่วโมงล่าสุด สูงสุด 8 งาน เฉพาะ `project_repo` ปัจจุบัน)
  พร้อมไฟล์ที่แก้ และโฟลเดอร์ `outbox/<งาน>/` ของแต่ละงาน

ข้อความถูกปิดค่าที่ดูเหมือนความลับ, ย่อ path ในเครื่องเป็น `~` และอ้างโฟลเดอร์แบบ `My Drive/AI-Bridge/...`
(ไม่ใส่ path ในเครื่องที่มีอีเมลบัญชี Drive)

ใช้คู่กับ Google Drive connector ของ AiPASS:

1. ตั้ง `bridge_root` ให้อยู่ใน Drive **บัญชีเดียวกับที่ connector ของ AiPASS ใช้**
   (ถ้าคนละบัญชี AiPASS จะเห็นโฟลเดอร์ AI-Bridge อีกอันที่ไม่มีงานของคุณ)
2. เปิดแอป Google Drive for Desktop ไว้ตลอด ถ้าแอปไม่ได้เปิด ไฟล์ไม่ขึ้นคลาวด์และ AiPASS
   จะเห็นแต่ของเก่า แอปนี้เคยหยุดเองหลายครั้ง สะพานจึงเช็กทุก 20 วินาที (ระหว่างที่งานรันด้วย)
   ถ้าแอปหยุด สะพานเปิดให้เองแบบไม่เด้งขึ้นหน้าจอ (`drive_auto_open`) ถ้าเปิดไม่ขึ้นจะเตือนครั้งเดียว
   ผ่าน `notify_channel` และลองใหม่ทุก 10 นาที `--status` จะขึ้น WARNING
   ใบงานที่ AiPASS สร้างในคลาวด์ลงเครื่องเป็นไฟล์ตัวแทน (ยังไม่มีเนื้อ) macOS ไม่ยอมให้บริการเบื้องหลัง
   โหลดไฟล์แบบนี้โดยปริยาย สะพานจึงขอสิทธิ์โหลดเองตอนเริ่ม (ไม่ต้องตั้ง Available offline) ถ้ายังโหลดไม่ได้
   เช่นแอป Drive หลุดล็อกอินหรือไม่มีเน็ต สะพานแจ้งเตือนครั้งเดียว และ `STATUS.md` ขึ้นว่าใบงานนั้น `stuck`
3. อัปโหลด Skill `aipass-planner` 1.7 ขึ้นไป Skill จะอ่าน `STATUS.md` ก่อนออกใบงานแรกของแชต
   และตอนที่ไม่มีผลที่วางไว้ในแชต

ทดสอบจริงแล้ว: AiPASS อ่าน `STATUS.md`, `result.json` และ `verify.log` จาก Drive ได้ถูกต้อง
แต่ละครั้งใช้เวลาประมาณ 1 ถึง 2.5 นาที ปุ่มดึงผลจึงยังเป็นทางที่เร็วกว่า ส่วนการให้ AiPASS
เขียนใบงานลง Drive เองยังไม่ได้ทดสอบ

ปิดได้ด้วย `status_file: off`

### โหมดอันตราย: `dangerously_auto_accept`

คล้าย `--dangerously-skip-permissions` ของ Claude: งานที่เทสต์ผ่านจะถูก merge เข้า
`auto_accept_branch` (ค่าเริ่มต้น `main`) ให้เลยโดยไม่ต้อง `--accept` ค่าเริ่มต้นปิด
เปิดแล้วสะพานจะพิมพ์คำเตือน `DANGER` ตอนเริ่ม

สิ่งที่ยังกันไว้เสมอแม้เปิดโหมดนี้:

- ต้องมี `verify_command` และต้องผ่าน งานที่ไม่ผ่านไม่ถูก merge
- merge เฉพาะเมื่อโปรเจกต์ checkout อยู่ที่ `auto_accept_branch` ถ้าคุณสลับไป branch อื่น จะหยุดชั่วคราว
- checkout ไม่สะอาด หรือ merge แล้ว conflict = ไม่ทำอะไร งานรอให้คนตรวจเหมือนเดิม
- **กันการแก้เทสต์ให้ผ่าน (`test_guard`, เปิดเป็นค่าเริ่มต้น):** ถ้า diff ลบไฟล์เทสต์, ทำให้บรรทัด
  assertion ในไฟล์เทสต์ลดลง (แก้ assertion เดิมไม่นับ) หรือเพิ่ม skip เช่น `t.Skip`, `@pytest.mark.skip`,
  `it.skip` งานยังเป็น `done` บน branch ของมัน แต่จะไม่ถูก merge อัตโนมัติ แจ้งเตือน สรุปผล และ
  `STATUS.md` จะขึ้น WARNING พร้อมรายการที่เจอ ให้คนตรวจก่อน `--accept`
  เป็นการเดาจาก diff ไม่ใช่การพิสูจน์ ปิดได้ด้วย `test_guard: false`
- ไม่ push ขึ้น GitLab/GitHub ตัวกัน secret / คำสั่งอันตราย / `HUMAN_AUTH_ONLY` ทำงานเหมือนเดิม
- แจ้งเตือนบอก sha ของ merge พร้อมคำสั่งย้อน `git revert -m 1 <sha>` และสรุปผลที่ส่งให้ AiPASS
  ยังแนบ diff ให้รีวิวย้อนหลัง

ข้อเสีย: เทสต์ผ่านไม่ได้แปลว่าถูกเสมอ (เช่น ลืมแก้ไฟล์ที่ไม่มีเทสต์คุม) ใช้กับ playground ก่อน

ข้อควรรู้:

- ไฟล์ลงเครื่องที่เปิด Chrome ถ้าสะพานรันอยู่คนละเครื่อง ให้ชี้ `extra_inbox` ไปโฟลเดอร์ที่ซิงก์ข้ามเครื่องแทน
- extension ขอสิทธิ์ `downloads`, `contextMenus`, `scripting`, `activeTab`, `storage` และ
  `http://127.0.0.1:8765/*` (อ่านผลจากสะพาน) ทำงานเฉพาะหน้า AiPASS / Gemini
  ไม่ส่งข้อมูลออกนอกเครื่องเอง ไม่มีไลบรารีภายนอก หลังอัปเดตให้กด Reload ที่ `edge://extensions`
- Chrome ที่องค์กรควบคุมอาจปิด Developer mode (นโยบาย `ExtensionDeveloperModeSettings`)
  ถ้าเปิดไม่ได้ ต้องขอ admin หรือใช้ Chrome profile ส่วนตัว
- ถ้ารันสะพานผ่าน launchd macOS อาจกันไม่ให้อ่าน `~/Downloads` ให้เพิ่ม python ใน
  Full Disk Access (System Settings → Privacy & Security)

## การตั้งค่า (`config.yaml`)

| คีย์ | ความหมาย | ค่าแนะนำ |
| --- | --- | --- |
| `bridge_root` | โฟลเดอร์รากของสะพาน | `./AI-Bridge` |
| `inbox_dir` | งานใหม่ที่รอคัดกรอง | `inbox` |
| `working_dir` | งานที่กำลังรัน | `working` |
| `approve_dir` | คิว HUMAN_AUTH_ONLY (เฉพาะรหัสผ่าน/แคปชา) | `auth-queue` |
| `outbox_dir` | ผลงานที่จะดึงกลับ | `outbox` |
| `done_dir` | งานจบ/ถูกปฏิเสธ | `done` |
| `min_age_seconds` | ไฟล์ใน inbox ต้องนิ่งกี่วินาทีก่อนถูกหยิบ (กันไฟล์ซิงก์ไม่ครบ) | `10` |
| `poll_seconds` | ระยะห่างการวนสแกน (วินาที) | `20` |
| `round_minutes` | เวลาสูงสุดต่องาน เกินแล้วฆ่าทั้ง process group | `25` |
| `max_wall_minutes` | หลังจากนี้ไม่เริ่มงานใหม่ (งานที่ค้างรอใน inbox) | `90` |
| `max_parallel` | จำนวนเลนขั้นต่ำ | `2` |
| `max_lanes` | เพดานเลน (สูงสุด `8`) — ตั้งเท่า `max_parallel` เพื่อปิดการขยายอัตโนมัติ | `4` |
| `ram_per_lane_mb` | RAM ว่างต่อ 1 เลน ใช้คำนวณจำนวนเลนอัตโนมัติ | `512` |
| `human_auth` | `keywords` (ดักจากคำค้น) / `marker` (ดักเฉพาะใบงานที่มี `HUMAN_AUTH_ONLY`) / `off` | `keywords` |
| `approve_required` | ดักงานสะอาดไว้รออนุมัติด้วยหรือไม่ (`false` = รันอัตโนมัติ) | `false` |
| `project_repo` | (ไม่บังคับ) git repo ที่จะแตก worktree ต่องาน | — |
| `worktree_base` | commit/branch ตั้งต้นของ worktree | `HEAD` |
| `branch_prefix` | คำนำหน้าชื่อ branch ของแต่ละงาน | `bridge/` |
| `setup_command` | (ไม่บังคับ) เตรียม worktree ก่อนตัวทำเริ่ม ครั้งเดียวต่องาน | `cd frontend && npm ci` |
| `setup_minutes` | เวลาสูงสุดของ `setup_command` | `10` |
| `verify_command` | (ไม่บังคับ) คำสั่งตรวจผลใน worktree ต้อง exit 0 จึงนับว่า done | `python -m pytest -q` |
| `verify_minutes` | เวลาสูงสุดของ `verify_command` | `10` |
| `max_retries` | verify ไม่ผ่านแล้วส่ง error กลับให้ตัวทำแก้ต่อได้กี่รอบ (`0` = ไม่ลองซ้ำ) | `2` |
| `worker_command` | คำสั่งรันงาน (`{task_file}`, `{outbox_dir}`, `{work_dir}`, `{repo_dir}`, `{task_id}`, `{model}` — quote ให้อัตโนมัติ) | ปรับตามเครื่อง |
| `model` | ชื่อโมเดลฟรีที่ใช้เป็นตัวทำ (ส่งผ่าน `{model}`) | ใส่รุ่นที่คุณมีสิทธิ์ |
| `fallback_worker_command` | ตัวทำสำรอง ใช้เมื่อตัวทำหลักทำงานนั้นไม่ได้เลย (exit ไม่เป็น 0 หรือไม่แก้อะไร) เริ่มใหม่จาก worktree สะอาด | ว่าง (ปิด) |
| `fallback_model` | `{model}` ของตัวทำสำรอง | เท่ากับ `model` |
| `fallback_auto_accept` | ให้ auto-accept งานจากตัวทำสำรองด้วย | `false` |
| `notify_channel` | แจ้งเตือนเมื่อจบงาน: `none` / `mac` / `webhook` (คั่นด้วย `,`) | `mac` |
| `results_auto_paste` | extension วางผลใหม่ลงช่องแชตเองเมื่อช่องว่าง (ไม่กดส่ง) | `false` |
| `results_first_hours` | ครั้งแรกที่ browser ดึงผล ย้อนหลังกี่ชั่วโมง | `6` |
| `results_diff_chars` | ตัด diff ในสรุปผลต่องานที่กี่ตัวอักษร (ถ้าถูกตัดจะบอกไว้) | `20000` |
| `dangerously_auto_accept` | **อันตราย** merge งานที่เทสต์ผ่านให้เลยโดยไม่มีคนตรวจ | `false` |
| `auto_accept_branch` | branch เดียวที่ auto-accept ยอม merge เข้า | `main` |
| `overlap_guard` | ใบงานที่ `Relevant files` ซ้ำกับงานที่กำลังรัน ให้รอจนงานนั้นจบ | `true` |
| `test_guard` | ไม่ auto-accept งานที่ลบ ข้าม หรือลด assertion ในเทสต์ ให้คนตรวจก่อน | `true` |
| `results_port` | พอร์ต (127.0.0.1) ที่ปุ่มดึงผลใน extension อ่าน `0` = ปิด | `8765` |
| `status_file` | ชื่อไฟล์สถานะใน `bridge_root` ที่ AiPASS อ่านจาก Drive (`off` = ปิด) | `STATUS.md` |
| `status_hours` | ผลล่าสุดใน `STATUS.md` ย้อนหลังกี่ชั่วโมง | `24` |
| `drive_auto_open` | เปิดแอป Google Drive ให้เองเมื่อมันหยุด (เฉพาะ `bridge_root` ใน Google Drive บน macOS) | `true` |
| `notify_webhook` | URL สำหรับ `webhook` เช่น `https://ntfy.sh/<topic>` (ส่งเข้ามือถือผ่านแอป ntfy) | - |
| `vault_path` | (ไม่บังคับ) คลังโน้ตที่จะเชื่อมลิงก์ `AI-Bridge/vault` | `./simple-brain-vault` |

## วิธีปรับจูนตามเครื่องของแต่ละคน

- **เครื่อง RAM น้อย** — ตั้ง `max_parallel: 1` และ `max_lanes: 1`
- **เครื่องแรง** — เพิ่ม `max_lanes` ได้ถึง `8` ถ้าใช้ `project_repo` แต่ละงานมี
  worktree ของตัวเองอยู่แล้ว จึงไม่เขียนไฟล์ทับกัน
- **โมเดลฟรีจำกัดโควตา** — เพิ่ม `poll_seconds` และลดจำนวนงานต่อรอบ
  เพื่อเว้นช่วงให้โควตาฟื้น
- **งานยาว** — เพิ่ม `max_wall_minutes` แต่ควรซอยงานย่อยให้จบใน `round_minutes`
- **ความปลอดภัย** — ตั้ง `approve_required: true` เฉพาะเมื่ออยากดัก **ทุกงาน**
  ไว้รออนุมัติใน `auth-queue` (งาน HUMAN_AUTH_ONLY เข้า `auth-queue` อยู่แล้วเสมอ)
  และใช้ `scan_secrets.py` ก่อน push ทุกครั้ง

## การเชื่อมโฟลเดอร์สะพาน

`ensure_tree()` สร้างโฟลเดอร์ย่อยทั้งหมดใต้ `bridge_root` และเขียน
`AI-Bridge/bridge.json` เป็นแผนที่พาธจริง ถ้าตั้ง `vault_path` ระบบจะเชื่อม
`AI-Bridge/vault` ไปยังคลังโน้ตให้อัตโนมัติ (ถ้าสร้าง symlink ไม่ได้จะเขียน
`AI-Bridge/vault_link.txt` ให้แทน) — ไม่มีการคัดลอกหรือลบโน้ตต้นทาง

## ความปลอดภัย

- สคริปต์จะ **ปฏิเสธ** งานที่มีอีเมล โทเค็น รหัสโฟลเดอร์ Drive รหัสผ่าน/IP ภายใน
  หรือพาธส่วนตัว และงานที่มีคำสั่งอันตรายแบบตรงตัว เช่น `rm -rf`, `del /f`,
  `drop table`, `git push --force`
- **ตัวกรองนี้เป็น regex ดักเบื้องต้น ไม่ใช่ sandbox** คำสั่งทำลายที่เขียนอ้อม ๆ
  (เช่น `shutil.rmtree(...)`, `find . -delete`) ผ่านได้ ถ้าตัวทำเป็น coding agent ที่เปิด
  auto-approve (เช่น `opencode run --auto`) ด่านจริงคือสิทธิ์ของตัว agent เอง:
  ตั้ง permission deny ใน config ของ agent, รันใน worktree, ใช้บัญชี/เครื่องที่ไม่มีของสำคัญ
- ชื่อไฟล์ใบงานไม่ถูกส่งเข้า shell (ใบงานถูกย้ายเป็น `task.md` และทุกค่าใน
  `worker_command` ถูก quote) ชื่อไฟล์อย่าง ``x$(cmd).md`` จึงรันคำสั่งไม่ได้
- ตัวทำไม่ได้รับ stdin (ปิดไว้) จึงไม่ค้างรอพิมพ์ และเมื่อหมดเวลาจะถูกฆ่าพร้อม process ลูก
  (ทดสอบกับ `opencode run` แล้ว: ฆ่าแล้ว agent หยุดแก้ไฟล์จริง)
- กด Ctrl-C หรือส่ง SIGTERM: ทุกเลนถูกฆ่าทั้ง process group งานที่ค้างได้สถานะ
  `interrupted` ใน `done/` (ไม่ถูกนำกลับเข้าคิวเอง) ถ้าเครื่องดับหรือโดน `kill -9`
  เลนที่ไม่มี `result.json` จะถูกรายงานเป็น `stale` ตอนเริ่มรอบถัดไป
- `worker_command` ที่มีคำสั่งทำลายไฟล์จะไม่ถูกรัน และโค้ด **ไม่ลบไฟล์ถาวร**
  (ใช้การย้าย/คัดลอกไป `done/` และลบ worktree/branch เฉพาะเมื่อสั่ง `--accept` / `--reject`)
- รัน `python scripts/scan_secrets.py .` ก่อน `git push` ขึ้นคลังสาธารณะ
  ให้ผลเป็น `OK: no secrets found` ทุกครั้ง
- อย่า commit `config.yaml` (มีใน `.gitignore` แล้ว) — ให้ commit เฉพาะ
  `config.example.yaml`

## การทดสอบ

```bash
python -m pytest tests -q
```

## สกิลประสานงาน (v3.4)

ดู `skills/aipass-bridge-coordinator/SKILL.md` (เวอร์ชัน **3.4**) สำหรับวิธีใช้เป็น
สกิลของ AI — สรุปหลักในรุ่นนี้:

- **อ่านเฉพาะบริบทที่คัดกรองแล้ว** — เปิดแชทใหม่ให้อ่านแค่
  `working/[EXAMPLE_ID]/task.md` (และ `preflight_context.md` ถ้าผู้วางแผนเขียนไว้ให้) ห้ามกวาดเปิด
  ไฟล์สำรองหรือล็อกดิบที่ค้างใน `outbox/`
- **จ่ายงานตรง รันขนานอัตโนมัติ** ตามหน่วยความจำที่วัดได้จริง ไม่เกิน `max_lanes`
  (ไม่พักรออนุมัติทุกงาน) และแยก git worktree ต่องานเมื่อตั้ง `project_repo`
- **`HUMAN_AUTH_ONLY` เฉพาะงานติดรหัสผ่านหรือแคปชา** — งานอื่นรันตรงอัตโนมัติ
- **ด่านตรวจหลักฐานเชิงประจักษ์ 0 โทเค็น** — ต้องมี patch/ไฟล์ผลจริง และ
  `verify_command` ผ่าน ก่อนบอกว่าเสร็จ
- **ย่อรหัสแฮชในรายงานไม่เกิน 8–12 ตัวอักษร** เพื่อให้เปิดอ่านง่าย
- **ไม่ใส่ค่าส่วนตัว** — ค่าที่เป็นความลับใช้ป้ายแทน เช่น `[YOUR_DRIVE_ID]`

## สกิลที่เกี่ยวข้อง

ดู `skills/aipass-bridge-coordinator/SKILL.md` สำหรับวิธีใช้เป็นสกิลของ AI
(โครงสร้างงาน คำสั่งตรวจ และเกณฑ์ผ่าน)

## สัญญาอนุญาต

MIT — ดู [LICENSE](LICENSE)
