# ⚡ Morning Tech Pulse: Autonomous Daily AI & System Design Agent

> An autonomous cloud-native intelligence agent that tracks **newly shipped AI models**, **tech-giant AI product ideas** (OpenAI, Google, DeepMind, Meta, NVIDIA, AWS, GitHub, Cloudflare), and **open-source developer tools**, distills them with **Groq LPUs**, compiles a clean **3-page executive PDF**, and delivers it straight to your inbox every morning at **$0 compute cost**.

---

## 💡 Why Morning Tech Pulse?

<div align="justify">

Staying updated as a developer is exhausting. Most tech newsletters are either 20-page walls of corporate marketing hype or dense academic research papers loaded with mathematical jargon that nobody has time to read before their morning standup.

**Morning Tech Pulse** was built to solve information overload:
* **Zero Marketing Fluff:** No buzzwords like *"game-changer"* or *"revolutionize"*. Just concrete facts, what was released, and why it matters to an engineer.
* **Beginner-Friendly & Intuitive:** Complex distributed systems (like distributed caching, rate limiting, and LSM trees) are explained using intuitive, memorable real-world analogies (like restaurant waiters and water buckets).
* **High-Signal 3-Page PDF:** Content is strictly organized across 3 dedicated pages with book-grade justified alignment, pure white editorial layout, and zero clutter.
* **100% Free & Automated ($0):** Runs entirely on free GitHub Actions CI/CD compute, free Groq LPU inference, and native Gmail SMTP with zero server hosting bills.

</div>

---

## 🏗️ Architecture & Daily Pipeline

```mermaid
flowchart LR
    Cron["External Cron Trigger / 07:47 AM IST"] --> Ingest["Concurrent Ingestion Engine: OpenRouter, HF Models, Tech Blogs, GitHub & HN"]
    Ingest --> Groq["Groq LPU Synthesis: Multi-Model Failover + Zero-Slop Filter"]
    Groq --> Engine["ReportLab PDF Engine: Adaptive 3-Page Executive PDF"]
    Engine --> Dispatch["Gmail SMTP SSL Dispatcher: Notification + PDF Attachment"]
    Dispatch --> Inbox["Inbox Delivery: Fresh 3-Page PDF at 07:47 AM IST Daily"]
```

### Runtime Execution Sequence (UML Sequence Diagram)

```mermaid
sequenceDiagram
    autonumber
    participant Cron as External Cron / Workflow Dispatch
    participant Guard as delivered_history.json Guard
    participant Feeds as Concurrent Feed Fetchers
    participant LLM as Groq LPU Failover Router
    participant PDF as ReportLab 3-Page Renderer
    participant SMTP as Gmail SMTP SSL (465)

    Cron->>Guard: Check same-day IST run guard
    par Parallel Signal Ingestion
        Feeds->>Feeds: Fetch OpenRouter + Hugging Face Trending models
        Feeds->>Feeds: Fetch Tech-Giant AI RSS/Atom + GitHub + HN
    end
    Feeds->>Guard: Deduplicate URLs, normalized titles & fuzzy overlap
    Feeds->>LLM: Synthesize structured briefing via openai/gpt-oss-120b
    opt Rate limit or schema error
        LLM->>LLM: Failover to qwen/qwen3.8-27b or openai/gpt-oss-20b
    end
    LLM->>PDF: Compile strict 3-page editorial PDF with clickable links
    PDF->>SMTP: Dispatch Morning_Tech_Pulse.pdf over SSL port 465
```

---

## 🧩 Visual n8n Workflow (12-Node Pipeline)

<div align="justify">

The repository includes [daily_tech_pulse_n8n.json](daily_tech_pulse_n8n.json), a complete export of the visual drag-and-drop workflow (explicitly pinned to `Asia/Kolkata` timezone with a 4-way Merge barrier and inline HTML digest). You can import this single JSON file directly into any **n8n** instance (Desktop, Docker, or Cloud):

</div>

![n8n Visual Workflow Canvas](assets/n8n_workflow_canvas.png)

```mermaid
flowchart TD
    N1["1. Schedule Trigger (07:47 AM IST)"] --> N2["2. Fetch Hacker News Top IDs"]
    N1 --> N3["3. Fetch GitHub Trending Repos"]
    N1 --> N10["4. Fetch OpenRouter New Models"]
    N1 --> N12["5. Fetch Tech Giant AI News"]
    N2 --> N4["6. Slice Top 8 Stories (Code Node)"]
    N4 --> N5["7. Get Story Details (HTTP Request)"]
    N5 --> M["8. Wait & Merge All Sources (4-Way Merge)"]
    N3 --> M
    N10 --> M
    N12 --> M
    M --> N6["9. Signal Aggregator"]
    N6 --> N7["10. Groq AI Synthesis (Zero-Slop Filter)"]
    N7 --> N8["11. Build Executive HTML Digest"]
    N8 --> N9["12. Gmail SMTP Node (SSL Port 465)"]
```

### Breakdown of the Pipeline:

<div align="justify">

1. **Schedule / Cloud Trigger:** Fires daily at **07:47 AM IST (02:17 UTC)** via external `workflow_dispatch` / `repository_dispatch` (native GitHub Actions `schedule` is disabled to eliminate 3–22 hour queue lag, backed by a same-day IST idempotency guard in `delivered_history.json`).
2. **Concurrent Signal Ingestion:** Pulls newly shipped models (OpenRouter catalog + Hugging Face Trending base models), official AI & tech-giant feeds (OpenAI, Google AI, DeepMind, Meta Engineering, NVIDIA, AWS ML, GitHub, Cloudflare, Hugging Face, TechCrunch AI), active non-fork GitHub repositories, and Hacker News launches in parallel.
3. **Deduplication & Anti-Repetition Engine:** Tracks canonical paper/article URLs, normalized titles, and fuzzy token overlap in `delivered_history.json` so topics, papers, and repos never repeat.
4. **Resilient Groq AI Synthesis:** Calls `openai/gpt-oss-120b` with exponential retries, JSON-mode fallback, and failover to `qwen/qwen3.8-27b` / `openai/gpt-oss-20b`, grounding links and star counts against fetched API truth.
5. **Adaptive ReportLab PDF Engine:** Escapes XML entities safely and enforces a strict 3-page layout with clickable source links on both Page 1 and Page 3.
6. **Gmail SMTP Node:** Authenticates via a 16-character Google App Password and dispatches securely over SSL (`smtp.gmail.com:465`) with retry protection.

</div>

---

## 📄 What Arrives in Your Inbox: 3-Page Sample Breakdown

Every morning, you receive an email with **`Morning_Tech_Pulse.pdf`** attached, strictly formatted to 3 balanced pages with book-grade justified alignment and clickable source links:

```
┌───────────────────────────────────────────────────────────────┐
│ PAGE 1: NEW AI MODELS SHIPPED & TECH GIANT AI IDEAS           │
│ • 5 crisp updates: newly launched models & company AI features│
│ • What shipped, the practical idea & clickable source links   │
├───────────────────────────────────────────────────────────────┤
│ PAGE 2: SYSTEM DESIGN MASTERCLASS (LEARNING TOPIC)            │
│ • The real-world problem (why databases crash under load)     │
│ • Intuitive mental model (restaurant waiter / bucket analogy) │
│ • Step-by-step request flow (Redis RAM check -> SQL -> TTL)   │
│ • Architectural trade-offs (cache invalidation, stampedes)    │
│ • Real production stories (Discord, Instagram, Netflix)       │
│ • Interview cheat sheet (what to say in engineering interviews)│
├───────────────────────────────────────────────────────────────┤
│ PAGE 3: STANDOUT DEVELOPER REPOSITORIES ACROSS TECH STACK     │
│ • 5 open-source projects (Full Stack, DevOps, Frontend, Tools)│
│ • What problem it solves, beginner overview & direct links    │
│ • Strictly zero terminal commands or code snippet clutter     │
└───────────────────────────────────────────────────────────────┘
```

### 📬 Mail Delivery Verified

The autonomous agent delivers directly to your inbox every morning via secure Gmail SMTP (SSL:465) with a dynamic subject headline, clean status card, and the compiled 3-page executive PDF attachment:

![Mail Delivery Verified](assets/mail_delivery_verified.png)


---

## 💰 The Zero-Cost ($0) Stack

Morning Tech Pulse is designed with frugality and efficiency in mind:

| Layer | Service / Tool | Cost | Why We Chose It |
| :--- | :--- | :--- | :--- |
| **Orchestration** | **GitHub Actions** | **$0** (Free Tier) | 2,000 free runner minutes/month; replaces the need for a 24/7 paid VPS. |
| **Visual Workflow** | **n8n Workflow** | **$0** (Free & Open) | Visual low-code graph exportable as standard JSON (`daily_tech_pulse_n8n.json`). |
| **AI Inference** | **Groq Cloud API** | **$0** (Free Tier) | Ultra-fast LPU inference (500+ tokens/sec) with zero cost. |
| **Signal Ingestion** | **Hugging Face & GitHub APIs** | **$0** (Public) | Authentic real-time model releases, papers, and open-source trends. |
| **Document Engine** | **ReportLab (Python)** | **$0** (Open Source) | Programmatic, pixel-perfect PDF rendering with strict page budgeting. |
| **Delivery** | **Gmail SMTP** | **$0** (Standard Google) | Official SSL delivery (`port 465`) without third-party email marketing fees. |

---

## 🚀 4-Minute Setup Guide

You can have Morning Tech Pulse delivering to your own inbox in 4 quick steps:

### 1. Get Your Free Groq API Key (1 min)
1. Head over to [console.groq.com](https://console.groq.com/) and sign in with Google or GitHub.
2. Go to **API Keys** &rarr; click **Create API Key**.
3. Copy your key (starts with `gsk_...`).

### 2. Generate a 16-Character Google App Password (1 min)
1. Open your [Google Account Security Settings](https://myaccount.google.com/security).
2. Ensure **2-Step Verification** is enabled.
3. In the search box at the top, type **"App passwords"** (or visit [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords)).
4. Enter `Morning Tech Pulse` &rarr; click **Create**.
5. Copy the 16-character code (e.g. `abcd efgh ijkl mnop`).

### 3. Add GitHub Repository Secrets (1 min)
In your forked or cloned repository on GitHub:
1. Navigate to **Settings &rarr; Secrets and variables &rarr; Actions**.
2. Click **New repository secret** and add these 4 variables:
   * `GROQ_API_KEY`: Your Groq key (`gsk_...`)
   * `SENDER_EMAIL`: Your Gmail address (e.g. `you@gmail.com`)
   * `RECEIVER_EMAIL`: Where to send the briefing (e.g. `you@gmail.com`)
   * `GMAIL_APP_PASSWORD`: The 16-character Google App Password.

### 4. Test Run (1 min)
1. Click the **Actions** tab in your GitHub repository.
2. Select **"Daily Morning Tech Pulse Cloud Dispatcher"** from the left menu.
3. Click **Run workflow** &rarr; **Run workflow**.
4. The workflow will complete in ~18 seconds. Check your Gmail inbox—your executive 3-page PDF is waiting for you!

---

## 🛠️ Local Development & Testing

Want to run the briefing locally on your computer?

```bash
# 1. Clone the repository
git clone https://github.com/vivek-kanugula/morning-tech-pulse.git
cd morning-tech-pulse

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure your local .env file
cp .env.example .env
# Edit .env with your GROQ_API_KEY, SENDER_EMAIL, RECEIVER_EMAIL, and GMAIL_APP_PASSWORD

# 4. Run the pipeline
python main.py
```

The script will ingest live signals, compile `Morning_Tech_Pulse.pdf`, and deliver it directly to your email inbox!

---

## Author

Built by **Vivek Kanugula** — [GitHub](https://github.com/vivek-kanugula) · [LinkedIn](https://linkedin.com/in/vivek-kanugula) · [Portfolio](https://portfolio.vivekstack.dev)

## License

Distributed under the **MIT License**. See [LICENSE](LICENSE) for more information. Built with curiosity and passion for clean, readable systems engineering.
