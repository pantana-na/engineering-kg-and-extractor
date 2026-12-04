# Plant Engineering Knowledge Graph: Turning Raw P&IDs & Engineering Docs into Graph-RAG and Knowledge Catalog with Agents

* **Status:** Ready for Publishing (Demo ID `2403`)
* **Document Owner:** [pantana](https://moma.corp.google.com/person/pantana) (`pantana@google.com`)
* **Tech Lead:** `pantana@google.com`
* **Demo Leads & Contributors:** `pantana@google.com` *(Demo Owner & Tech Lead)*, `simandi@google.com` *(Cloud Demo Operations — Click-To-Deploy Modularization & Review)*
* **Document Self-link:** [docs/demo-guide.md](https://github.com/cloud-gtm/2403-plant-engineering-knowledge-graph-turning-raw-pids-engineering-docs-into-graph-rag-and-knowledg/blob/main/docs/demo-guide.md) *(also accessible via the **Demo Guide** button on [go/demos/demo/2403](https://demospace.corp.goog/demo/2403))*
* **Link to go/demos:** [go/demos/demo/2403](https://demospace.corp.goog/demo/2403) (`http://go/demos/demo/2403`) *(Click-To-Deploy, video recording, customization skills, codebase & resources)*
* **Source Code Repository (Cloud GTM):** https://github.com/cloud-gtm/2403-plant-engineering-knowledge-graph-turning-raw-pids-engineering-docs-into-graph-rag-and-knowledg
* **Hosting Path:** Path A — Self-Hosted Argolis **Click-To-Deploy** (`/click-to-deploy`) with **Cloud Run Native IAP** (`iap_enabled = true`, zero `allUsers`), **pre-extracted OKF `.md` bundle (`335` files)**, **cached 300-DPI vision sheets (`67` sheets)**, and **pre-populated Cloud Spanner Knowledge Graph + Dataplex Universal Catalog**

> **Sharing Note for `go/demos` Submission:** When copying this guide into Google Docs for `go/demos`, right-click the document → **Share** → set General Access to **Alphabet (All Google FTE) — Viewer**, and share with `alphabet-extendedworkforce@google.com` (Viewer) and `googlers-intern@google.com` (Viewer).

---

## Table of Contents

1. [Executive Summary & Architecture Overview](#introduction-and-overview)
2. [Argolis Set Up & Access](#argolis-set-up)
3. [License & Restrictions](#license-and-restrictions)
4. [Setup & Argolis Automated Deployment — "Click-To-Deploy"](#setup)
5. [5–7 Minute Live Demo Script (Workbench App + Knowledge Catalog + Spanner Studio)](#live-demo-script)
   - [Demo Flow & Pacing at a Glance](#demo-flow-and-pacing)
   - [Quick Engineering Cheat Sheet (Plain English)](#engineering-cheat-sheet)
   - [2-Minute Pre-Demo Setup (3 Browser Tabs)](#pre-demo-setup)
   - [Step 1: Raw Engineering P&ID Before Extraction (`0:00 – 0:45`)](#step-1-raw-pid)
   - [Step 2: Why Basic AI Fails & How Gemini 4 Multimodal Solves It (`0:45 – 1:15`)](#step-2-gemini-multimodal)
   - [Step 3: Inspect Extracted `RH-E-9A` OKF Markdown (`1:15 – 2:00`)](#step-3-okf-markdown)
   - [Step 4: Set the Maintenance Scenario (`2:00 – 2:20`)](#step-4-scenario)
   - [Step 5: Google Cloud Knowledge Catalog — Governance & Lineage (`2:20 – 3:30`)](#step-5-knowledge-catalog)
   - [Step 6: Cloud Spanner Studio — GQL Blast Radius & Hybrid Search Risk Queries (`3:30 – 5:00`)](#step-6-spanner-studio)
   - [Step 7: Highlight Spanner Hybrid Search & Pivot to Natural Language (`5:00 – 5:25`)](#step-7-hybrid-pivot)
   - [Step 8: Natural Language AI Agent Execution (`5:25 – 6:30`)](#step-8-query-agent)
6. [Extended Walkthrough & Q&A Backup Queries (10–15 Min Deep Dive)](#extended-walkthrough)
7. [Output & Validation](#output)
8. [Organization Policies](#organization-policies)
9. [Costs & Cost-Saving Tips](#costs)
10. [Qwiklabs & Learning Resources](#qwiklabs)
11. [Feedback, Summary & Demo Release Notes](#feedback)

---

## 1. Executive Summary & Architecture Overview {#introduction-and-overview}

### The Business Problem (In Plain English)
In industrial plants—oil & gas, chemicals, power generation, and heavy manufacturing—mission-critical engineering truth is trapped inside thousands of unstructured files:
- **Piping & Instrumentation Diagrams (P&IDs)** — dense 11"×17" scanned or CAD blueprints packed with tiny valve tags, instrument bubbles, pipe sizes, and off-sheet arrows.
- **Process Data Sheets & PFDs** — equipment ratings, metallurgy, design limits, and stream balances.
- **Operating & Inspection Manuals** — 80+ page maintenance, corrosion, and NDT guides.
- **Safety Standards & Management of Change (MOC) Packages** — HAZOP guides, Risk Assessment Matrices (`RAC`), and field change notices that override older drawings.

Basic OCR and text-chunking AI fail on these PDFs because they lose spatial topology—how pipes, pumps, valves, and safety interlocks physically connect across drawing sheets. As a result, when a critical asset needs maintenance, engineers spend **hours or days** manually cross-checking drawings to answer two vital questions: *"What else will be impacted?"* and *"What are the safety risks?"*

### What This 5–7 Minute Demo Proves
Following one real safety-critical asset—**`RH-E-9A` (Residual Heat Removal Loop A Heat Exchanger)**—you will showcase four Google Cloud capabilities working together end-to-end:

1. **Read Complex Blueprints with Gemini 4 Multimodal → Open Knowledge Format (OKF):** Starting from a dense raw P&ID PDF inside our **Unified Workbench (`Extractor Studio`)**, show how **Gemini 4** visually reads multi-tile 300-DPI blueprints, reconciles multi-sheet sources, converts them into clean **OKF v0.2 Markdown**, and automatically flags cross-drawing conflicts (`⚠️ CONFLICT`).
2. **Trust Governance & Lineage (Google Cloud Knowledge Catalog / Dataplex):** Open **Knowledge Catalog** in the Cloud Console to inspect live governance aspects (`323` concepts, `1,492` entities, `3,913` assertions, `109` conflicts, `5,215` lineage edges), trace 3-stage **OpenLineage** (Raw PDFs → GCS OKF Markdown → Cloud Spanner Graph), and discover cataloged Spanner graph & lineage tables.
3. **Map Blast Radius & Risk in One Database (Cloud Spanner Studio):** Putting ourselves in a maintenance scenario (*"We need to take `RH-E-9A` offline"*), run two zero-coding queries in **Cloud Spanner Studio**: an interactive visual **ISO GQL Blast Radius Graph (`55` paths)** and a single-query **Graph-Scoped Hybrid Search** combining **ISO GQL**, **Exact Full-Text (`SEARCH`)**, and **Native Vertex AI Vector Search (`ML.PREDICT` + `COSINE_DISTANCE`)** with **Reciprocal Rank Fusion (RRF)**.
4. **Ask in Plain English—No SQL or GQL Needed (Google ADK Query Agent):** Switch back to our **Unified Workbench (`Knowledge Graph & Query`)**, pick one of the **6 node-type-aware Demo Queries** or type a plain-English maintenance request, and watch the ADK agent autonomously call Spanner Graph, Hybrid Search, Lineage, and 5-Stage HAZOP tools to deliver a complete, citation-grounded **Blast Radius & Pre-/Post-Mitigation Risk Assessment** in seconds—synchronized with our interactive **Topology / Flow Trace / Blast Radius** Blueprint SVG Graph.

**Bottom Line:** Instead of stitching together disconnected OCR tools, graph databases, vector stores, and catalogs, **Gemini 4 + Knowledge Catalog + Cloud Spanner + Google ADK Agents** give engineering teams one governed platform to turn raw plant documents into fast, auditable operational decisions.

### Target Audience
- **Executives & Operations Leaders (Manufacturing, Energy, Chemicals, Utilities):** Cutting HAZOP/maintenance prep time from days to seconds while surfacing cross-document design conflicts before work begins.
- **Process, Mechanical & Safety Engineers:** Interactive P&ID tracing, instant parameter provenance, conflict audits, and structured Pre-/Post-Mitigation HAZOP risk matrices.
- **Enterprise & Cloud Architects / Developers:** Production reference architecture for **Google ADK**, **Gemini 4**, **Cloud Spanner Enterprise (ISO GQL + Native `ML.PREDICT` + ANN Vector + FTS)**, **Dataplex Knowledge Catalog & OpenLineage**, and **IAP-protected Cloud Run Services + 24h Batch Jobs**.

### High-Level Architecture

```mermaid
flowchart LR
    User["Engineer / Presenter\n(Browser — IAP Authenticated)"] --> UI
    User --> CatalogConsole["Google Cloud Console\nKnowledge Catalog (Dataplex)"]
    User --> SpannerStudio["Google Cloud Console\nCloud Spanner Studio"]

    subgraph CloudRun["Google Cloud Run (asia-southeast1, Native IAP)"]
        UI["Unified Workbench\nokf-engineering-workbench\n3-Tab Blueprint UI: Knowledge Graph & Query + Extractor Studio + Live Digital Twin"]
        Job["24h Batch Worker\nokf-pipeline-job\n20p Map-Reduce Extract + Deterministic Sync"]
    end

    subgraph GCS["Google Cloud Storage"]
        Raw[("reference/raw/\nP&IDs, Manuals, Standards,\nDatasheets, PFDs, MOCs")]
        Cache[("cache/multimodal_v8/\nSHA-256 Vision Cache")]
        Bundle[("okf-bundles/\nOKF v0.2 Markdown (.md)")]
    end

    subgraph ADK["Google ADK Agents (Gemini 4 @ global)"]
        Ext["Agent 1: extracter_orchestrator\ngemini-4-carbon (8 Tools)\n+ Failover: gemini-4-hydrogen [LOW]"]
        Qry["Agent 2: okf_spanner_query_orchestrator\ngemini-4-hydrogen (7 Tools)"]
    end

    subgraph Store["Knowledge Graph & Governance"]
        Sync[["Deterministic .md-Only Sync\n(Zero PDF Reads / Zero LLM)"]]
        Spanner[("Cloud Spanner Enterprise\n• OkfKnowledgeGraph (ISO GQL)\n• OkfTextEmbeddingModel & OkfTwinAnomalyModel (ML.PREDICT)\n• 768-d ANN Vector + TOKENLIST FTS + 4 TTL Twin Tables")]
        Dataplex[("Knowledge Catalog (Dataplex)\n& OpenLineage")]
    end

    UI -->|"Upload / Interactive Extract"| Ext
    UI -->|"Trigger Batch Job"| Job
    Job --> Ext
    Raw -->|"6-Path Adaptive Extractor"| Ext
    Ext <--> Cache
    Ext -->|"Read-Merge-Upsert"| Bundle
    Bundle --> Sync
    Sync --> Spanner
    Sync --> Dataplex
    UI <-->|"Multi-Turn Graph-RAG Chat"| Qry
    Qry <-->|"100% Spanner SQL + GQL + RRF"| Spanner
    SpannerStudio <-->|"Visual GQL + Hybrid SQL"| Spanner
    CatalogConsole <-->|"Aspects + OpenLineage"| Dataplex
    UI <-->|"Live Hierarchy, Graph, Dossier, Dataplex"| Spanner
```

---

## 2. Argolis Set Up & Access {#argolis-set-up}

> **Note:** Skip this section if you already have a Self-Managed Argolis GCP Organization (`admin@<your-ldap>.altostrat.com`).

### Environment: Argolis (`go/argolis`)
- CEs are encouraged to deploy this demo into their own Argolis Self-Managed Organization (SMO) using the **Click-To-Deploy** button on [go/demos/demo/2403](https://demospace.corp.goog/demo/2403).
- **Important:** Automated **Click-To-Deploy** works **only with Argolis Self-Managed Orgs (SMO)**.
- Don't have an Argolis GCP Environment yet? Check eligibility at [go/argolis-eligibility](http://goto.google.com/argolis-eligibility) and request your environment at [go/argolis](https://cloud-environments.googleplex.com/).

### Open GCP Cloud Console
- Open [Google Cloud Console](https://console.cloud.google.com) using a dedicated Chrome profile signed in with your Argolis credentials (`admin@<your-ldap>.altostrat.com`, see `go/argolis-tips`).

---

## 3. License & Restrictions {#license-and-restrictions}

All included demo documents in `reference/raw/` are **100% public, non-proprietary engineering documents** (zero customer confidential data):

| Category Folder | Included Public Documents | Origin / License |
| :--- | :--- | :--- |
| `reference/raw/pid/` | `ML101620329-part-1.pdf` through `ML101620329-part-8.pdf` *(38 P&ID sheets)* | Public US Nuclear Regulatory Commission (NRC) ADAMS archive — Seabrook Station License Renewal P&IDs (`ML101620329`) |
| `reference/raw/operating_manuals/` | `Inspection_Manual_for_Heat_Exchangers_1.pdf` *(84 pages)* | Public refinery heat exchanger inspection & NDT technical manual |
| `reference/raw/standards/` | `HAZOP_Training_Guide.pdf` *(9 pages)*, `Risk_Assessment_Matrix.pdf` *(5 pages)* | Public process safety HAZOP methodology & Risk Assessment Matrix training guides |
| `reference/raw/data_sheets/`, `pfd/`, `moc/` | Ready for live upload during demo | Supports `.pdf`, `.xlsx`, `.xlsm`, `.csv`, `.docx`, `.png`, `.jpg`, `.jpeg`, `.webp` |

- **Code License:** Internal Google Cloud GTM demo repository (`https://github.com/cloud-gtm/2403-plant-engineering-knowledge-graph-turning-raw-pids-engineering-docs-into-graph-rag-and-knowledg`).

---

## 4. Setup & Argolis Automated Deployment — "Click-To-Deploy" {#setup}

This demo ships with an official Cloud Demo Platform **`/click-to-deploy/`** Terraform suite bundling **pre-extracted OKF `.md` files (`335` files)** and **pre-cached 300-DPI vision sheets (`67` sheets)** under `click-to-deploy/demo/terraform/terraform-modules/scripts/seed_data/`. Deploying into your Argolis project automatically populates **Cloud Spanner (`323` concepts, `1,492` entities, `3,913` assertions, `2,273` 768-d vectors, `5,215` lineage edges)** and **Dataplex Universal Catalog (`SYNCED_LIVE`)** in ~2.5 minutes (zero 5-hour LLM extraction wait) and protects the workbench behind **Cloud Run Native Identity-Aware Proxy (IAP)**.

### Option A (Recommended) — 1-Click Argolis Deployment via `go/demos` UI (`Click-To-Deploy`)

![go/demos Demo 2403 — Click-To-Deploy UI](./images/go-demos-click-to-deploy-ui.jpg)

1. **Open the Demo 2403 page on `go/demos`:**
   Go to **[go/demos/demo/2403](https://demospace.corp.goog/demo/2403)** (`http://go/demos/demo/2403`).
2. **Click the blue `Click-To-Deploy` button** in the top action bar (next to `Edit Demo`, `Customization Skills`, and `Demo Guide`).
   - *(Optional)* You can also click **`Code in GitHub`** to browse the synced Cloud GTM repository or **`Customization Skills`** to explore available demo customization skills.
3. **Follow the on-screen Argolis deployment prompt** and confirm your Argolis Self-Managed Organization (SMO).
4. **Wait for the completion email (~15 minutes):**
   - You will receive an email notification once provisioning completes with your newly created project ID.
   - The new project appears in your Argolis SMO under the **`Argolis-click-to-deploy`** folder in [Google Cloud Console](https://console.cloud.google.com).
5. **What Click-To-Deploy provisions automatically (zero manual steps):**
   - Enables all `20` required Google Cloud APIs (`click-to-deploy/org_policy/project_config.json`) with **zero org-policy relaxations**.
   - Provisions a dedicated VPC + Cloud NAT, least-privilege Runtime & Cloud Build Service Accounts, Artifact Registry, GCS bucket, and **Cloud Spanner Enterprise (`100 PU`)** with DDL v2 (`OkfTextEmbeddingModel` + `idx_okf_chunks_vec` ANN Vector Index).
   - Builds the unified container image, uploads `reference/raw/` (`11` PDFs) + `335` pre-extracted OKF `.md` files + `67` cached 300-DPI vision sheets, and runs `okf-pipeline-job` (`JOB_MODE=sync`, `SYNC_MODE=FULL_MIRROR`) to populate **Cloud Spanner** and **Dataplex Universal Catalog**.
   - Deploys **`okf-engineering-workbench`** on Cloud Run with **Native IAP enabled (`iap_enabled = true`, zero `allUsers`)** and automatically grants `roles/iap.httpsResourceAccessor` to your Argolis org domain (`domain:<your-ldap>.altostrat.com`).
6. **Launch the Workbench:**
   - Sign in to [Google Cloud Console](https://console.cloud.google.com) in your Argolis Chrome profile (`admin@<your-ldap>.altostrat.com`).
   - Select your newly deployed project → navigate to **Cloud Run → Services → `okf-engineering-workbench`** → click the **Service URL** (`https://okf-engineering-workbench-...a.run.app`).
   - Authenticate via the Google IAP login screen using your Argolis account — the pre-seeded Knowledge Graph, Extractor Studio, Spanner DB, and Knowledge Catalog are ready immediately!

---

### Option B — Manual Two-Step Terraform Deployment (C2D Standard CLI)

If you want to deploy manually into an existing empty Argolis project (e.g., `test-kg-02`) from your local terminal or Cloud Shell:

1. **Clone the Cloud GTM repository:**
   ```bash
   git clone https://github.com/cloud-gtm/2403-plant-engineering-knowledge-graph-turning-raw-pids-engineering-docs-into-graph-rag-and-knowledg.git
   cd 2403-plant-engineering-knowledge-graph-turning-raw-pids-engineering-docs-into-graph-rag-and-knowledg
   ```

2. **Authenticate with your Argolis account (`admin@<your-ldap>.altostrat.com`):**
   ```bash
   gcloud auth login
   gcloud auth application-default login
   gcloud config set project "YOUR_ARGOLIS_PROJECT_ID"
   ```

3. **Step 1 — Enable APIs & Prerequisites (`click-to-deploy/org_policy`):**
   ```bash
   cd click-to-deploy/org_policy
   terraform init
   terraform apply -var="project_id=YOUR_ARGOLIS_PROJECT_ID"
   ```

4. **Step 2 — Deploy Demo Infrastructure, Pre-Seeded Data & IAP Workbench (`click-to-deploy/demo/terraform`):**
   ```bash
   cd ../demo/terraform
   terraform init
   terraform apply \
     -var="project_id=YOUR_ARGOLIS_PROJECT_ID" \
     -var="project_name=YOUR_PROJECT_NAME" \
     -var="project_number=$(gcloud projects describe YOUR_ARGOLIS_PROJECT_ID --format='value(projectNumber)')" \
     -var="org_id=$(gcloud projects get-ancestors YOUR_ARGOLIS_PROJECT_ID --format='value(id,type)' | awk '$2==\"organization\"{print $1; exit}')" \
     -var="gcp_account_name=$(gcloud config get-value account)" \
     -var="deployment_service_account_name=" \
     -var="data_location=" \
     -var="secret_stored_project="
   ```
   - **Optional Overrides:**
     - Grant IAP to specific groups/users (e.g., Shared Hosted Google org): `-var='iap_access_members=["group:everyone@google.com"]'`
     - Start with an empty Spanner DB for live extraction testing: `-var="seed_preextracted_data=false"`
   - Open the printed **`workbench_iap_url`** in your Argolis Chrome profile when `terraform apply` finishes!

---

### Option C — Shell CLI Deployment (`bootstrap_gcp_project.sh` + `./deploy.sh`)
If you prefer shell scripts for iterative development (note: `./deploy.sh` uploads raw PDFs and deploys the Cloud Run service/job, but does **not** automatically unpack the pre-extracted `.md` seed archive):
```bash
cp .env.example .env
# Edit .env with GOOGLE_CLOUD_PROJECT, DESTINATION_GCS_BUCKET, etc.
bash scripts/bootstrap_gcp_project.sh
./deploy.sh --target unified_web    # Deploys with Native IAP + auto org-domain binding
./deploy.sh --target pipeline_job   # Deploys 24h Cloud Run batch job
```

---

## 5. 5–7 Minute Live Demo Script (Workbench App + Knowledge Catalog + Spanner Studio) {#live-demo-script}

- **Total Time:** **5–7 Minutes** *(target pace: ~6 minutes 30 seconds)*
- **Zero Live Coding:** Every step is clicking a document, typing a plain-English question, or clicking **Run** on two pre-pasted Cloud Spanner Studio tabs.
- **100% Live-Verified:** Every query, table name, tag, rank, and response below was verified live on a clean-slate Click-To-Deploy project (`test-kg-02`, `asia-southeast1`).

### Demo Flow & Pacing at a Glance {#demo-flow-and-pacing}

| Time | Demo Step | Surface / Browser Tab | Core Takeaway |
| :--- | :--- | :--- | :--- |
| `0:00 – 0:45` | **Step 1:** Raw P&ID PDF Before Extraction | **Tab 1:** Unified Workbench (`Extractor Studio`) | Dense scanned P&ID (`ML101620329-part-1.pdf`, p. 5, `RH-E-9A`) |
| `0:45 – 1:15` | **Step 2:** Why Basic AI Fails & Gemini 4 Multimodal | **Tab 1:** Unified Workbench (`Extractor Studio`) | 300-DPI 7-tile vision fuses P&IDs + manuals + standards into OKF |
| `1:15 – 2:00` | **Step 3:** Inspect Extracted `RH-E-9A` OKF Markdown | **Tab 1:** Unified Workbench (`Extractor Studio`) | Clean OKF `.md` readable by humans & AI + cross-train `⚠️ CONFLICT` |
| `2:00 – 2:20` | **Step 4:** Set the Maintenance Scenario | Verbal Transition | *"We need to take `RH-E-9A` offline—what is the blast radius & risk?"* |
| `2:20 – 3:30` | **Step 5:** Explore Governance & 3-Stage Lineage | **Tab 2:** Knowledge Catalog (Dataplex Console) | Governed aspects (`323` concepts / `109` conflicts / `5,215` lineage edges) + cataloged Spanner graph & lineage tables |
| `3:30 – 5:00` | **Step 6:** Blast Radius & Risk Assessment Queries | **Tab 3:** Cloud Spanner Studio Console | Visual ISO GQL Blast Radius Graph (`55` paths) + Graph-Scoped Hybrid Search (`ML.PREDICT` + `SEARCH` + RRF) |
| `5:00 – 5:25` | **Step 7:** Highlight Hybrid Search & Pivot | **Tab 3:** Cloud Spanner Studio Console | Keyword + Vector + GQL in one DB—*but engineers shouldn't write SQL!* |
| `5:25 – 6:30` | **Step 8:** Natural Language AI Agent Execution | **Tab 1:** Unified Workbench (`Knowledge Graph & Query`) | ADK agent invokes Spanner tools in plain English for full Blast Radius + 5-Stage HAZOP Risk Matrix + interactive Blueprint Graph overlays |

---

### Quick Engineering Cheat Sheet (Plain English) {#engineering-cheat-sheet}

Only a handful of real plant tags appear on screen—think of them like a building's safety-critical emergency cooling loop:
- **`RH-E-9A` (Hero Asset)** = **Residual Heat Removal (RHR) Loop A Heat Exchanger** *(Vault No. 1, Safety Class 2 tube side / Safety Class 3 shell side cooler that removes reactor decay heat; carries a real **`⚠️ CONFLICT`** on asymmetric 10CFR 54.4 AMR scope coloring of its vent/drain valves `RH V82..V88` vs. Train B sibling `RH-E-9B`)*.
- **Upstream Supply:** Containment Emergency Sump **`CBS-TK-101A`**, RWST **`CBS-TK-8`**, & RCS Loop 1 Hot Leg → RHR Pump **`RH-P-8A`** *(via locked-open `RH V9`)* → **`RH-E-9A`** *(plus `20"` **`20207-CCW-LOOP-A`** shell-side Component Cooling Water)*.
- **Downstream Impact:**
  - **Low-Head SI / Shutdown Cooling:** `RH-E-9A` → `RH-HCV-606` *(Locked Open except midloop)* → `MOV RH-V22` → Containment **`X-11`** → **RCS Loops 1 & 2 Cold Legs** *(protected by 600 PSIG thermal relief **`RH-V13`** → `SI-RV-HEADER-20446A`)*.
  - **Post-LOCA Piggyback Suction (Critical):** `MOV RH-V35` (**Interlock B**) supplies cooled sump water to Intermediate-Head Safety Injection Pump **`SI-P-6A`** (→ `X-25`) and Charging/High-Head SI Pump **`CS-P-2A`**.
  - **Radiation Drains & Vents:** Eight `3/4"` shell/head vents & channel drains (`RH V81`–`RH V88`) discharging to Vault 1 drain **`DR-154`**.
- **Safety Interlocks & Controls:** Bypass valve **`RH-FCV-618`** (`NC FC`), Outlet Hand-Control Valve **`RH-HCV-606`** (`LO Note 8`), Outlet Temp Gauge **`RH TI 608`**, Pump Min-Flow **`FIS-610` / `FCV 610` (Interlock G)**, and Piggyback Switchover **`RH-V35` (Interlock B)**.

---

### 2-Minute Pre-Demo Setup (Open These 3 Tabs Before the Call) {#pre-demo-setup}

Replace `<YOUR_PROJECT_ID>` with your Click-To-Deploy project ID (e.g., `test-kg-02`) and `<WORKBENCH_IAP_URL>` with your Cloud Run `okf-engineering-workbench` HTTPS URL:

1. **Tab 1 — Unified Engineering Workbench (`Knowledge Graph & Query` + `Extractor Studio`, IAP-Protected):**
   `<WORKBENCH_IAP_URL>` *(sign in with your Argolis Chrome profile once before the call — opens in **Light Industrial Blueprint** mode on **`Knowledge Graph & Query`** by default; toggle **`🌙 Dark Blueprint`** in the top-right header if presenting in a dim room)*
   - *Prep:* Click **`Extractor Studio`** in the top bar and have `pid/ML101620329-part-1.pdf` (Page 5) and `equipment/RH-E-9A` (under **`OKF Bundle`** — auto-hydrates from GCS on click with zero manual reload) ready to click.
2. **Tab 2 — Google Cloud Knowledge Catalog (Dataplex Universal Catalog Console):**
   `https://console.cloud.google.com/dataplex/search?project=<YOUR_PROJECT_ID>`
   - *Tip:* In the left filter rail, filter **Project = `<YOUR_PROJECT_ID>`** (or keep **"Natural language search"** toggled **ON**) so only your deployed project's catalog assets appear at the top.
3. **Tab 3 — Cloud Spanner Studio (`okf-knowledge-spanner` → `okf_knowledge_graph`):**
   `https://console.cloud.google.com/spanner/instances/okf-knowledge-spanner/databases/okf_knowledge_graph/studio?project=<YOUR_PROJECT_ID>`
   - *Prep Trick:* Open **two SQL editor tabs** ahead of time — paste **Query 6A (Visual GQL Blast Radius Map)** in Editor Tab 1 and **Query 6B (Graph-Scoped Hybrid Search Risk Assessment)** in Editor Tab 2. During the live demo, just click **Run**!

---

### Step 1: Show Raw Engineering P&ID Before Extraction (`0:00 – 0:45`) {#step-1-raw-pid}

#### [Click Here]
1. Start on **Tab 1** (`<WORKBENCH_IAP_URL>`) in the **`Extractor Studio`** tab.
2. In the **Left Pane (`Raw Docs`)**, click **`pid/ML101620329-part-1.pdf`** and jump to **Page 5** *(Drawing `PID-1-SI-LR20448`, Safety Injection / Residual Heat Removal Low Head Injection)*.
3. Zoom into **`RH-E-9A` (RHR Loop A Heat Exchanger)** (Col `4.0`, Row `G–H`, upper-right area) so the audience clearly sees the heat exchanger surrounded by tiny valve tags (`RH V9`, `RH V81..V88`), `12"`/`20"` piping lines, `CCW Loop A` nozzles, and off-sheet arrows (`20449 M`).

#### [Say This]
> *"Let's start with what plant engineers actually deal with every day. This is a real raw piping and instrumentation diagram—`ML101620329-part-1.pdf`, page 5.*
>
> *Zooming in right here, you see our hero asset: **`RH-E-9A`—the Residual Heat Removal Loop A Heat Exchanger**. Notice how every critical engineering detail—its `12"` tube inlet, `20"` Component Cooling Water shell nozzles, eight `3/4"` drain/vent valves (`RH V81` through `V88`), temperature gauges, and off-sheet arrows to Drawing `LR20449`—is locked inside dense visual symbols."*

---

### Step 2: Why Basic AI Fails & How Gemini 4 Multimodal Solves It (`0:45 – 1:15`) {#step-2-gemini-multimodal}

#### [Stay on Page 5 Zoomed on `RH-E-9A`]

#### [Say This]
> *"If you drop a raw blueprint like this into a basic OCR or text-chunking RAG pipeline, it falls apart. Plain text extraction loses spatial topology—it cannot tell which pipe connects `RH-P-8A` into `RH-E-9A`, which valves sit on a bypass vs. a drain, or how Sheet 5 links to an entirely different P&ID package.*
>
> *To solve that, our Extractor Agent uses **Gemini 4's native multimodal vision**—automatically detecting whether a document is a scanned P&ID, vector CAD drawing, hybrid manual, or spreadsheet. For dense P&IDs, it extracts lossless pixels or renders at **300 DPI**, slices each sheet into **7 overlapping zoom tiles** (1 full overview + 6 zoomed 3×2 crops with center bridges so no tag is cut in half), and fuses drawings with companion manuals and HAZOP standards into a clean, standardized **Open Knowledge Format (OKF v0.2)**."*

---

### Step 3: Inspect Extracted `RH-E-9A` OKF Markdown (`1:15 – 2:00`) {#step-3-okf-markdown}

#### [Click Here]
1. Still in **Tab 1 (`Extractor Studio`)**, switch the Left Pane from **`Raw Docs`** to **`OKF Bundle`** and click **`equipment/RH-E-9A`** *(loads immediately on cold start via on-demand GCS auto-hydration—no manual reload needed)*.
2. Scroll briefly through the structured Markdown:
   - **YAML Frontmatter & Metadata:** `tag: RH-E-9A`, `sources` (`ML101620329-part-1.pdf` + `ML101620329-part-2.pdf`), `status: stable`, `verified: human:expert-chemical-engineer`.
   - **Design Data & Instrumentation:** `SAFETY CLASS 2 & 3`, `Vault No. 1`, `RH-HCV-606 (LO NOTE 8)`, `RH-FCV-618 (NC FC)`, `RH TI 608`.
   - **Connections & Stream Summary:** `STR-A-19` (`RH-P-8A` → `RH-E-9A`), `STR-A-22` (`20207-CCW-LOOP-A`), `STR-A-24` (`DR-154` drains `RH V81..V88`), `STR-A-21-LR20449` (`RH-E-9A` → `X-11`), and `SI-P6A-PIGGYBACK-LR20449` (`RH-E-9A` → `SI-P-6A` via `RH-V35` Interlock B).
   - **Hazards & Safeguards:** Point out the **`⚠️ CONFLICT`** automatically flagged by the agent — asymmetric 10CFR 54.4 AMR scope coloring on Train A (`RH-E-9A` `RH V82..V88` RED) vs. identical Train B (`RH-E-9B` `RH V75/V76/V78/V79` GREEN)!
   - Click **`Show Sources`** on the **`Referenced PDF Sources`** card to show clickable source traceability.

#### [Say This]
> *"Here is the exact result for **`RH-E-9A`** in Open Knowledge Format Markdown. Instantly, both a **human engineer** and an **AI agent** can read and audit its safety class, every upstream and downstream piping connection reconciled across Part 1 and Part 2, its interlock notes, and even a real **cross-train `⚠️ CONFLICT`** on AMR scope coloring between `RH-E-9A` and `RH-E-9B`.*
>
> *From here, a deterministic `.md`-only sync—with **zero PDF reads and zero LLM calls**—publishes governance metadata and OpenLineage to **Google Cloud Knowledge Catalog** and populates **Cloud Spanner**."*

---

### Step 4: Set the Maintenance Scenario (`2:00 – 2:20`) {#step-4-scenario}

#### [Verbal Transition as You Switch to Tab 2]

#### [Say This]
> *"Now put yourself in a plant operations lead's shoes: **imagine `RH-E-9A` needs maintenance and we have to take it offline.** Before anyone closes a valve on a Safety Class 2 heat exchanger, we need two answers immediately:*
> 1. *A complete **Impact Analysis (Blast Radius)**—which upstream pumps, cooling headers, downstream containment penetrations, safety injection pumps, and interlocks are affected?*
> 2. *A formal **Risk Assessment**—what hazards, thermal relief limits, drawing conflicts, and Risk Assessment Matrix (`RAC`) stop-work rules apply?*
>
> *Let's check **Google Cloud Knowledge Catalog** first to verify our governed assets and end-to-end data lineage."*

---

### Step 5: Google Cloud Knowledge Catalog — Governance & Lineage (`2:20 – 3:30`) {#step-5-knowledge-catalog}

Switch to **Tab 2 (`https://console.cloud.google.com/dataplex/search?project=<YOUR_PROJECT_ID>`)**.

#### [Click & Paste — Query 5A: Governed OKF Assets & Governance Aspect Metrics]
1. With Project filtered to **`<YOUR_PROJECT_ID>`**, type into the search bar and press **Enter**:
   ```text
   OKF Spanner Knowledge Graph
   ```
   *(Live-verified `#1` result on `test-kg-02`: **`OKF Spanner Knowledge Graph, Vector & Lineage DB`** in entry group **`okf-knowledge-assets`**!)*
2. **[Click]** **`OKF Spanner Knowledge Graph, Vector & Lineage DB`** and inspect the **Overview / Aspects (`OKF Governance & Lineage Template` / `okf-governance-template`)** panel:
   - **`domain_profile`:** `process_manufacturing_plant`
   - **`total_concepts`:** `323`
   - **`total_entities`:** `1,492`
   - **`total_assertions`:** `3,913`
   - **`conflict_count`:** `109` *(cross-document discrepancies tracked for audit)*
   - **`total_lineage_edges`:** `5,215`
3. Show the **3-Stage Governed Pipeline** inside **`okf-knowledge-assets`** *(plus OpenLineage emitted automatically by `okf-pipeline-job`)*:
   - **Stage 1 (Raw Blueprints):** `Immutable Raw Engineering PDFs (Datasheets, P&IDs, Manuals, Standards)` (`gs://<project>-okf-knowledge/reference/raw`)
   - **Stage 2 (Curated OKF Spec):** `OKF Equipment-Centric Markdown Bundle V3` (`gs://<project>-okf-knowledge/okf-bundles/engineering-kg-demo`)
   - **Stage 3 (Operational Graph & Vector DB):** `OKF Spanner Knowledge Graph, Vector & Lineage DB` (`okf-knowledge-spanner.okf_knowledge_graph`)

#### [Optional 15-Second Follow-Up — Query 5B: Auto-Cataloged Spanner Graph & Lineage Tables]
Paste into the Knowledge Catalog search bar and press **Enter**:
```text
FactLineageEdges
```
*(Live-verified top hit: **`FactLineageEdges`** — and searching `OkfKnowledgeGraph` or `OkfConcepts` surfaces the live Cloud Spanner Property Graph and backing tables automatically cataloged alongside the governed OKF entries!)*

#### [Say This]
> *"In **Google Cloud Knowledge Catalog**, governance and lineage are built right into the platform. Searching `OKF Spanner Knowledge Graph` immediately surfaces our governed graph database with live aspect metrics—**323 concepts, 1,492 entities, 3,913 assertions, 109 flagged conflicts, and 5,215 claim-level lineage edges**—linked across all three stages from immutable raw PDFs to OKF Markdown in Cloud Storage to Cloud Spanner, right alongside auto-cataloged tables like `FactLineageEdges`.*
>
> *Now let's switch to **Cloud Spanner Studio** to run our maintenance **Blast Radius** and **Risk Assessment** directly on the operational database."*

---

### Step 6: Cloud Spanner Studio — GQL Blast Radius & Hybrid Search Risk Queries (`3:30 – 5:00`) {#step-6-spanner-studio}

Switch to **Tab 3 (`https://console.cloud.google.com/spanner/instances/okf-knowledge-spanner/databases/okf_knowledge_graph/studio?project=<YOUR_PROJECT_ID>`)**.

#### Step 6A: Visual Blast Radius Map via Spanner Graph (`ISO GQL`) (`~40 sec`)
1. **[Click]** pre-pasted **Editor Tab 1** and click **Run** *(live-verified on `test-kg-02`: returns **`55` paths** across upstream supply, downstream impact, and safety instruments!)*:
   ```sql
   GRAPH OkfKnowledgeGraph
   -- 1) Upstream supply feeding RH-E-9A (1-2 hops: Sump CBS-TK-101A, RWST CBS-TK-8, Pump RH-P-8A, CCW Loop A)
   MATCH p_up = (up:Entity)-[:CONNECTS_TO]->{1,2}(target:Entity {canonical_tag: 'RH-E-9A'})
   WHERE up.canonical_tag <> 'RH-E-9A'
   RETURN SAFE_TO_JSON(p_up) AS blast_radius_path
   UNION ALL
   -- 2) Downstream impact from RH-E-9A (1-2 hops: SI-P-6A, Penetration X-11, RCS Cold Legs 1 & 2, DR-154, Relief Header)
   MATCH p_dn = (target:Entity {canonical_tag: 'RH-E-9A'})-[:CONNECTS_TO]->{1,2}(dn:Entity)
   WHERE dn.canonical_tag <> 'RH-E-9A'
   RETURN SAFE_TO_JSON(p_dn) AS blast_radius_path
   UNION ALL
   -- 3) Monitoring controls & interlocks on RH-E-9A (RH-HCV-606, RH-FCV-618, RH TI 608, RC-PI-601)
   MATCH p_inst = (inst:Entity)-[:MONITORS_OR_TRIPS]->(target:Entity {canonical_tag: 'RH-E-9A'})
   RETURN SAFE_TO_JSON(p_inst) AS blast_radius_path;
   ```
2. **[IMPORTANT CLICK]:** In the bottom Results pane, switch from `Table` to the **`Graph`** tab!
3. **[Say This while clicking `RH-E-9A` at the center of the graph]:**
   > *"With one native **ISO GQL** query—running directly over our relational Spanner tables with zero ETL and zero separate graph database—we instantly render the full maintenance **blast radius** around `RH-E-9A`:*
   > - *Upstream: Sump **`CBS-TK-101A`**, RWST **`CBS-TK-8`**, and RHR Pump **`RH-P-8A`**, plus `20"` **`20207-CCW-LOOP-A`** cooling water.*
   > - *Downstream: taking `RH-E-9A` offline impacts Containment Penetration **`X-11`** (feeding **RCS Loops 1 & 2 Cold Legs**), post-LOCA piggyback suction to Safety Injection Pump **`SI-P-6A`**, relief header **`SI-RV-HEADER-20446A`**, and Vault 1 drain **`DR-154`**.*
   > - *Plus every valve and instrument monitoring `RH-E-9A`—like locked-open **`RH-HCV-606`**, bypass **`RH-FCV-618`**, and **`RH TI 608`**."*

---

#### Step 6B: Unified GQL + Native `ML.PREDICT` Vector + Full-Text RRF Risk Assessment (`~50 sec`)
1. **[Click]** pre-pasted **Editor Tab 2** and click **Run** *(100% live-verified on `test-kg-02`!)*:
   ```sql
   WITH
     -- 1) GQL Blast Radius & Governing Risk Standards Scope around RH-E-9A
     BlastRadiusConcepts AS (
       SELECT concept_id, MIN(impact_role) AS impact_role
       FROM (
         SELECT 'equipment/RH-E-9A' AS concept_id, '1_TARGET_EQUIPMENT' AS impact_role
         UNION ALL
         SELECT concept_id, '2_UPSTREAM_SUPPLY' AS impact_role FROM GRAPH_TABLE (
           OkfKnowledgeGraph
           MATCH (up:Entity)-[:CONNECTS_TO]->{1,2}(t:Entity {canonical_tag: 'RH-E-9A'})
           WHERE up.canonical_tag <> 'RH-E-9A'
           RETURN up.concept_id AS concept_id
         )
         UNION ALL
         SELECT concept_id, '3_DOWNSTREAM_IMPACT' AS impact_role FROM GRAPH_TABLE (
           OkfKnowledgeGraph
           MATCH (t:Entity {canonical_tag: 'RH-E-9A'})-[:CONNECTS_TO]->{1,2}(dn:Entity)
           WHERE dn.canonical_tag <> 'RH-E-9A'
           RETURN dn.concept_id AS concept_id
         )
         UNION ALL
         SELECT concept_id, '4_SAFETY_INTERLOCK' AS impact_role FROM GRAPH_TABLE (
           OkfKnowledgeGraph
           MATCH (inst:Entity)-[:MONITORS_OR_TRIPS]->(t:Entity {canonical_tag: 'RH-E-9A'})
           RETURN inst.concept_id AS concept_id
         )
         UNION ALL
         SELECT concept_id, '5_RISK_GOVERNANCE' AS impact_role
         FROM OkfConcepts
         WHERE category IN ('standards', 'hazop', 'hazards', 'sources')
       )
       GROUP BY concept_id
     ),
     -- 2) Native Vertex AI Embedding directly inside Spanner SQL (zero external ML server)
     QueryVector AS (
       SELECT ARRAY(
         SELECT CAST(v AS FLOAT32)
         FROM UNNEST(embeddings.values) AS v WITH OFFSET pos
         ORDER BY pos
       ) AS q_vec
       FROM ML.PREDICT(
         MODEL OkfTextEmbeddingModel,
         (SELECT 'RH-E-9A heat exchanger maintenance isolation loss of cooling cavitation radiation drain Interlock B Interlock G Risk Assessment Matrix RAC stop work' AS content)
       )
     ),
     -- 3) Exact Keyword Search (Full-Text TOKENLIST) scoped to Blast Radius + Standards
     KeywordCandidates AS (
       SELECT item.chunk_id, off + 1 AS keyword_rank
       FROM UNNEST(
         ARRAY(
           SELECT AS STRUCT c.chunk_id
           FROM OkfSectionChunks AS c
           JOIN BlastRadiusConcepts AS b ON c.concept_id = b.concept_id
           WHERE SEARCH(c.ChunkTokens, '"RH-E-9A" OR "Interlock B" OR "Interlock G" OR "RAC 1" OR "Risk Assessment Matrix" OR "600 PSIG" OR "SI-P-6A" OR "RH-HCV-606" OR cavitation')
           ORDER BY SCORE(c.ChunkTokens, '"RH-E-9A" OR "Interlock B" OR "Interlock G" OR "RAC 1" OR "Risk Assessment Matrix" OR "600 PSIG" OR "SI-P-6A" OR "RH-HCV-606" OR cavitation') DESC, c.chunk_id
           LIMIT 40
         )
       ) AS item WITH OFFSET AS off
     ),
     -- 4) AI Semantic Vector Search (COSINE_DISTANCE) scoped to Blast Radius + Standards
     VectorCandidates AS (
       SELECT item.chunk_id, off + 1 AS vector_rank
       FROM UNNEST(
         ARRAY(
           SELECT AS STRUCT c.chunk_id
           FROM OkfSectionChunks AS c
           JOIN BlastRadiusConcepts AS b ON c.concept_id = b.concept_id
           CROSS JOIN QueryVector AS q
           WHERE c.embedding IS NOT NULL
           ORDER BY COSINE_DISTANCE(c.embedding, q.q_vec) ASC, c.chunk_id
           LIMIT 40
         )
       ) AS item WITH OFFSET AS off
     ),
     -- 5) Reciprocal Rank Fusion (RRF): blend Keyword + AI Vector ranks fairly
     RrfFused AS (
       SELECT
         COALESCE(k.chunk_id, v.chunk_id) AS chunk_id,
         k.keyword_rank,
         v.vector_rank,
         (
           IF(k.keyword_rank IS NOT NULL, 1.0 / (60.0 + k.keyword_rank), 0.0) +
           IF(v.vector_rank IS NOT NULL, 1.0 / (60.0 + v.vector_rank), 0.0)
         ) AS rrf_score
       FROM KeywordCandidates AS k
       FULL OUTER JOIN VectorCandidates AS v ON k.chunk_id = v.chunk_id
     ),
     -- 6) Pick the single highest-scoring evidence passage per impacted concept / standard
     TopPerConcept AS (
       SELECT
         ARRAY_AGG(
           STRUCT(
             b.impact_role,
             c.concept_id,
             c.section_heading,
             c.has_conflict,
             f.keyword_rank,
             f.vector_rank,
             f.rrf_score,
             SUBSTR(REPLACE(c.header_preserved_markdown, '\n', ' '), 1, 180) AS risk_and_impact_evidence
           )
           ORDER BY f.rrf_score DESC
           LIMIT 1
         )[OFFSET(0)] AS best
       FROM RrfFused AS f
       JOIN OkfSectionChunks AS c ON c.chunk_id = f.chunk_id
       JOIN BlastRadiusConcepts AS b ON c.concept_id = b.concept_id
       GROUP BY c.concept_id
     )
   SELECT
     best.impact_role,
     best.concept_id,
     best.section_heading,
     best.has_conflict,
     best.keyword_rank,
     best.vector_rank,
     ROUND(best.rrf_score, 5) AS hybrid_rrf_score,
     best.risk_and_impact_evidence
   FROM TopPerConcept
   ORDER BY best.rrf_score DESC
   LIMIT 12;
   ```

2. **What Appears in the Results Table (Live-Verified on `test-kg-02`):**

   | # | `impact_role` | `concept_id` | `has_conflict` | `keyword_rank` | `vector_rank` | `hybrid_rrf_score` | Why It Matters |
   | :-: | :--- | :--- | :-: | :-: | :-: | :-: | :--- |
   | **1** | `1_TARGET_EQUIPMENT` | `equipment/RH-E-9A` | `false` | `#6` | **`#1`** | `0.03154` | Target asset function, Safety Class 2/3, `RH-HCV-606`, `X-11`, `RH-V35` |
   | **2** | `5_RISK_GOVERNANCE` | `hazards/spent-fuel-pool-and-safety-injection-overpressure-thermal-and-interlock-hazards` | `false` | **`#4`** | `#16` | `0.02878` | Overpressure, thermal relief & safety interlock hazards |
   | **3** | `2_UPSTREAM_SUPPLY` | `equipment/RH-P-8A` | **`true`** | `#14` | **`#9`** | `0.02801` | Upstream RHR pump hazards & conflict flag (lifted by Vector!) |
   | **4** | `3_DOWNSTREAM_IMPACT` | `equipment/X-11` | `false` | **`#3`** | `#39` | `0.02597` | Containment Penetration `X-11` (rescued from `#39` by Keyword!) |
   | **5** | `4_SAFETY_INTERLOCK` | `equipment/RH-E-9B` | **`true`** | `#38` | **`#7`** | `0.02513` | Redundant Train B backup + AMR conflict (lifted from `#38` by Vector!) |
   | **6** | `3_DOWNSTREAM_IMPACT` | `equipment/SI-P-6A` | `false` | **`#9`** | `#37` | `0.02480` | Downstream Safety Injection Pump piggyback suction hazard |
   | **7** | `4_SAFETY_INTERLOCK` | `instruments/sf-and-si-pid-instrumentation-interlocks-and-relief` | `false` | `#21` | `#30` | `0.02346` | Master Safety Interlock & Overpressure Relief Valve Schedule |
   | **8** | `5_RISK_GOVERNANCE` | `sources/risk-assessment-matrix` | `false` | **`#10`** | **`null`** | `0.01429` | **Pure vector missed it (`null`) — Keyword rescued RAM!** |
   | **11** | `5_RISK_GOVERNANCE` | `sources/inspection-manual-for-heat-exchangers-1` | `false` | **`null`** | **`#19`** | `0.01266` | **Pure keyword missed it (`null`) — AI vector rescued Heat Exchanger Manual!** |

---

### Step 7: Highlight Spanner Hybrid Search & Pivot to Natural Language (`5:00 – 5:25`) {#step-7-hybrid-pivot}

#### [Stay on Query 6B Results Table, Pointing at `keyword_rank` vs. `vector_rank`]

#### [Say This]
> *"Look at what Cloud Spanner just did in **one single SQL query**—combining **ISO GQL Graph Traversal**, **Exact Full-Text Search (`SEARCH`)**, and **Native Vertex AI Semantic Vector Search (`ML.PREDICT` + `COSINE_DISTANCE`)** with **Reciprocal Rank Fusion**:*
> - *For **`sources/risk-assessment-matrix`** (Row 8), pure AI vector search **completely missed it (`null`)**, while exact keyword search rescued it right into the Top 10.*
> - *Conversely, for **`sources/inspection-manual-for-heat-exchangers-1`** (Row 11), strict keyword search **completely missed it (`null`)**, while AI semantic search surfaced our 84-page Heat Exchanger Inspection Manual!*
> - *And for **`equipment/RH-P-8A`** and **`equipment/X-11`**, blending both ranks pulled every affected upstream, downstream, and conflicting asset cleanly into the top rows.*
>
> *Normally you'd stitch together a graph DB, a search engine, and a vector DB. Cloud Spanner does all three in one operational system.*
>
> ***Now—here's the best part: plant engineers shouldn't have to write SQL or GQL to get this answer! Let's ask our AI Agent in plain English instead.***"

---

### Step 8: Natural Language AI Agent Execution (`5:25 – 6:30`) {#step-8-query-agent}

#### [Click Here]
1. Switch back to **Tab 1 (`<WORKBENCH_IAP_URL>`)** and click **`Knowledge Graph & Query`** in the top navigation bar.
2. In the Left Pane (**`OKF Plant Registry`** — color-coded **`Equipment`** \| **`Concepts`** tabs with single-level **`All Units`** filter and **`Conflicts`** chip), search or click **`RH-E-9A`** under **`Equipment`** *(note the synchronized Right Context Studio showing **`🕸️ Knowledge Graph`** with live **`Topology` / `Flow Trace` / `Blast Radius`** overlays, **`1–3 Hop`** selector, **`CONNECTS_TO` / `MONITORS_OR_TRIPS` / `DERIVED_FROM`** edge filters, and clickable Inspector Dock, alongside **`🏛️ Dossier`** and **`📄 Dataplex & Lineage`**—all reading 100% from Spanner & Dataplex, zero PDF reads)*.
   - *Optional 5-second visual pop:* Click **`Blast Radius`** (or **`Flow Trace`**) in the right-pane graph toolbar to show animated directional flow and concentric BFS impact rings around `RH-E-9A`!
3. Either click **`⚡ Demo Queries ▾`** (6 node-type-aware queries dynamically bound to `RH-E-9A`, also shown as clickable cards on the initial Welcome Hero) **or** paste and submit this exact natural-language prompt in the **Center Pane**:
   ```text
   Run impact analysis (blast radius) and risk assessment for equipment RH-E-9A. I will put this on maintenance
   ```
4. As the agent responds *(live-verified on `test-kg-02` with `gemini-4-hydrogen`)*, briefly highlight:
   - **Autonomous ADK Tool Calling Under the Hood:** Point out the live tool trace as the agent invokes **`lookup_entity_and_parameters`**, **`traverse_equipment_connectivity_graph`**, **`execute_multistage_risk_and_hazop_query`**, **`trace_data_lineage_and_conflicts`**, and **`hybrid_search_okf_spanner`**—zero hand-written SQL/GQL required!
   - **Complete, Citation-Grounded Output:**
     - **Blast Radius Table (Hop 1 → Hop 3):** Upstream supply (`RH-P-8A`, `CBS-TK-101A`, `CBS-TK-8` RWST, `20207-CCW-LOOP-A`), Vault 1 radiation drains (`DR-154` via `RH V81..V88`), downstream cold-leg injection (`RH-HCV-606` → `X-11` → RCS Loops 1 & 2), critical post-LOCA piggyback suction loss (`RH-V35` **Interlock B** → `SI-P-6A` & `CS-P-2A`), pump min-flow (`FCV 610` **Interlock G**), and Train B backup dependency (`RH-E-9B` / `RH-P-8B`).
     - **5-Stage HAZOP Risk Matrix (Pre-Mitigation vs. Post-Mitigation):** Grounded in `Risk_Assessment_Matrix.pdf` (`RAC 1` Red *Stop/Immediate Correction* → mitigated to `RAC 3` Yellow *Corrective Attention* after verifying Train B operability, RWST suction, and radiation drain controls).
     - **Explicit Cross-Drawing `⚠️ CONFLICT` Callout:** Flags the asymmetric 10CFR 54.4 AMR scope boundary on `RH-E-9A` vs. `RH-E-9B` drain valves for engineering verification before maintenance work begins.

#### [Say This — Closing Punchline (`15 Seconds`)]
> *"Look at that full circle in under six minutes: we started with a dense, scanned P&ID PDF, used **Gemini 4 Multimodal** to convert it into structured **OKF Markdown**, governed its metrics and 3-stage lineage in **Google Cloud Knowledge Catalog**, ran unified **Graph + Full-Text + Native Vector Hybrid Search** inside a single **Cloud Spanner** database, and put a **Google ADK AI Agent** on top so any plant engineer can run an instant, 100%-cited maintenance blast radius and risk assessment in plain English."*

---

## 6. Extended Walkthrough & Q&A Backup Queries (10–15 Min Deep Dive) {#extended-walkthrough}

Use these optional steps and copy-paste prompts when you have extra time or receive audience questions:

### A. 6-Path Adaptive Document Extraction Reference (If Asked *"How Does It Handle Other Formats?"*)

| Document Type | How `Extractor Studio` Handles It |
| :--- | :--- |
| **1. Scanned / Raster P&IDs** *(e.g. `ML101620329-part-1..8.pdf`)* | Lossless 1:1 pixel extraction from PDF `FlateDecode` XObjects → **7 overlapping PNG tiles** (1 full overview + 6 zoomed 3×2 crops with Center Bridges) → **Gemini 4 Vision**. |
| **2. True Vector AutoCAD P&IDs** | Rasterizes vector CAD paths at **300 DPI** (`pdftoppm`) → same **7 overlapping PNG tiles** → **Gemini 4 Vision**. |
| **3. Hybrid Searchable P&IDs / Mixed Manuals** *(e.g. `Inspection_Manual_for_Heat_Exchangers_1.pdf`)* | Combines native `application/pdf` + **300-DPI 7-PNG tiles** + deterministic `pypdf` text; auto-isolates landscape diagram pages into 1-page windows and batches prose into 4-page windows. |
| **4. Standard Printed PDFs** *(e.g. `HAZOP_Training_Guide.pdf`, `Risk_Assessment_Matrix.pdf`)* | Native `application/pdf` in 4-page windows + deterministic `pypdf` text (no unnecessary tiling). |
| **5. Spreadsheets & Word Docs** (`.xlsx`, `.xlsm`, `.csv`, `.docx`) | **100% lossless pure-Python OOXML/CSV parser** converting equipment registers and valve lists directly to Markdown tables with zero OCR cost. |
| **6. Standalone Images** (`.png`, `.jpg`, `.jpeg`, `.webp`) | Raw image bytes at `MEDIA_RESOLUTION_HIGH` directly to Gemini 4 Vision. |

- **Built-In Resilience & 100+ Page Map-Reduce Scale:**
  - **20-Page Map-Reduce Slicing:** PDFs exceeding `20` pages (e.g., 84-page manuals or 200+ page packages) automatically execute in deterministic 20-page slices with non-destructive `merge_existing=True` upsert and per-slice GCS checkpointing (100% page coverage, zero silent sampling drops).
  - **Streaming Keep-Alives & `504` Failover:** Both Gemini 4 Vision (`300 s`/window) and the ADK Orchestrator (`360 s` RPC timeout, `max_llm_calls=25` SAIF `DMS` cap) stream SSE `include_thoughts=True` keep-alives (filtered cleanly from output) and automatically fail over to **`gemini-4-hydrogen` (`thinking_level="LOW"`)** on `504 DEADLINE_EXCEEDED`; completed vision sheets stay cached permanently in GCS (`cache/multimodal_v8/`) by SHA-256 hash.
  - **Post-Vision Auto-Matching:** `process_raw_pdf_tool` cross-checks discovered tags against the existing OKF bundle in `< 5 ms`, eliminating wasted `not_found` inspection turns on brand-new assets.

### B. Optional Live Upload, Interactive Extract & 24-Hour Cloud Run Jobs
- **Live Upload (`Extractor Studio` → `⇧ Upload Doc`):** Upload any `.pdf`, `.xlsx`, `.docx`, `.csv`, or image (up to `50 MB`) into `data_sheets`, `pid`, `pfd`, `operating_manuals`, `standards`, or **`moc`** (Management of Change), then click **`Extract + Sync (Interactive)`** *(use `Risk_Assessment_Matrix.pdf` or a cached P&ID for a fast 2-minute live run; refreshing the page reconnects automatically via cursor polling, and the live running banner includes **`View Progress`** and **`Cancel`** buttons. Selecting a PDF over `40` pages also displays a non-blocking advisory banner with a 1-click **`Batch Job →`** shortcut)*.
- **24h Batch Scale (`Batch Extract + Sync (Job)` & `Jobs` Drawer):** Show `okf-pipeline-job` executions supporting `extract`, `sync` (MD5-skipping deterministic `.md` → Spanner + Dataplex sync), and `extract_and_sync` (24-hour Cloud Run Job timeout with the same 20-page Map-Reduce slicing).

### C. Copy-Paste Backup Queries for `Knowledge Graph & Query`

1. **Instant Plant-Wide Conflict Audit:**
   > `Audit all cross-document conflicts (⚠️ CONFLICT) currently recorded in the Knowledge Graph. Summarize the top 5 discrepancies, showing both values and which PDF drawings disagree.`
2. **Spent Fuel Pool Purification Train Trace (`part-1.pdf`):**
   > `Trace the complete upstream and downstream piping path around Fuel Pool Prefilter F-33 (2 hops), listing all inline valves, bypass lines, line sizes, and differential pressure switches.`
3. **One-Click 5-Stage HAZOP Study (`SI-P-6A`):**
   > `Run a 5-stage HAZOP study for Safety Injection Pump SI-P-6A covering No/Low Flow, High Pressure, and Loss of Cooling Water. Include a Pre-Mitigation vs. Post-Mitigation Risk Matrix grounded in our plant Risk Assessment Matrix.`
4. **Forward Revision Blast Radius (What breaks if a P&ID is revised?):**
   > `If drawing ML101620329-part-1.pdf (PID-1-SI-LR20448) is revised, what is the forward blast radius? List all impacted equipment, concepts, and parameters.`
5. **Heat Exchanger Inspection Manual Hybrid Search (`Inspection_Manual_for_Heat_Exchangers_1.pdf`):**
   > `What are the NACE RP-0170 austenitic stainless steel shutdown passivation requirements to prevent polythionic acid stress corrosion cracking (PTA SCC) in heat exchangers?`
6. **Multi-Turn Session Memory (Ask 3 Prompts in Sequence):**
   - Turn 1: `What equipment is directly connected downstream of pump P-12?`
   - Turn 2: `What differential pressure instrument monitors the prefilter in that train, and which valve isolates its bypass?`
   - Turn 3: `Now run a 5-stage HAZOP study for a plugged filter (High Differential Pressure / Low Flow) on that prefilter using our plant Risk Assessment Matrix.`
7. **Live Governance Inspection:**
   > `Inspect the Dataplex Universal Catalog governance metadata and OpenLineage status for our Engineering Knowledge Graph.`

---

## 7. Output & Validation {#output}

After **Click-To-Deploy** finishes (verified live on clean-slate Argolis projects `engineering-knowledge-graph-01` and `test-kg-02`), validate the environment:

1. **IAP Security Gate (Zero Public Access):**
   - Unauthenticated `curl -sI <workbench_iap_url>` returns **`HTTP 302`** redirecting to Google IAP OAuth (`accounts.google.com` → `iap.googleapis.com`).
   - Cloud Run IAM policy contains **zero `allUsers`** bindings (only `service-<project_number>@gcp-sa-iap.iam.gserviceaccount.com` holds `roles/run.invoker`).
2. **Pre-Seeded GCS Artifacts (`gs://<project_id>-okf-knowledge/`):**
   - **`335`** pre-extracted OKF `.md` files (`okf-bundles/engineering-kg-demo/`)
   - **`67`** cached 300-DPI vision sheet transcriptions (`cache/multimodal_v8/`)
   - **`11`** immutable raw engineering PDFs (`reference/raw/`)
3. **Cloud Spanner Live Counts (`okf-knowledge-spanner` / `okf_knowledge_graph`):**
   - **`323`** OKF Concepts (`equipment/`, `instruments/`, `units/`, `hazards/`, `hazop/`, `procedures/`, `standards/`, `sources/`)
   - **`1,492`** Engineering Entities, **`3,913`** Fact Assertions (**`109`** verified `⚠️ CONFLICT` flags)
   - **`1,267`** `CONNECTS_TO` process edges, **`1,272`** `MONITORS_OR_TRIPS` instrument loops, **`5,215`** `DERIVED_FROM` lineage edges, **`61`** `RawSourceDocuments`
   - **`2,273 / 2,273` (`100%`)** 768-d vector-embedded chunks (`text-embedding-005` via native Spanner `ML.PREDICT` + `idx_okf_chunks_vec` ANN index)
4. **Knowledge Catalog (Dataplex Universal Catalog):** `catalog_sync_status: SYNCED_LIVE` (`okf-knowledge-assets` entry group, `okf-governance-template` aspect, **4** governed entries including `okf-spanner-digital-twin-telemetry` + **3** OpenLineage run events).
5. **Live Digital Twin Tab (Optional 2-Minute Bonus Showcase):** Click **`Live Digital Twin`** in the top Workbench bar to inspect the dynamically compiled ISA-101 2D P&ID schematic (`RHR / SI Loop A (RH-E-9A)` + all Spanner plant units), inject a fault scenario (e.g., `Fault: Overpressure → Relief` or `Fault: Loss of Cooling`), watch live `T1 SPANNER LIMIT` and `T2 AI (ML.PREDICT)` (`OkfTwinAnomalyModel` → `gemini-4-hydrogen`) alarms trigger with Spanner-persisted `Live 60s / 15m / 1h / 24h` sparklines, edit a dynamic threshold live in `Equipment Details`, or run Read-Only **`✨ Diagnose`** grounded in Cloud Spanner & PDFs.
6. **Automated Test Suite (`pytest`):**
   ```bash
   PYTHONPATH=. .venv/bin/pytest tests/ evals/test_eval_benchmarks.py -q
   ```

---

## 8. Organization Policies {#organization-policies}

This demo requires **zero Organization Policy relaxations** (`click-to-deploy/org_policy/project_config.json` sets `"constraints": []`) and automatically enables all `20` required Google Cloud APIs (`orgpolicy`, `serviceusage`, `cloudresourcemanager`, `iam`, `compute`, `run`, `cloudbuild`, `artifactregistry`, `aiplatform`, `spanner`, `storage`, `dataplex`, `datalineage`, `iap`, `modelarmor`, `dlp`, `logging`, `monitoring`, `cloudtrace`, `secretmanager`):

| Organization Policy | Required Change? | How This Demo Handles It |
| :--- | :---: | :--- |
| **`constraints/iam.allowedPolicyMemberDomains`** *(Domain Restricted Sharing)* | **NO relaxation required** | **Zero `allUsers` IAM bindings!** Enforces **Cloud Run Native IAP (`iap_enabled = true`)** and dynamically resolves the deploying project's own Argolis organization domain (`domain:<deployer-org-domain>`) for `roles/iap.httpsResourceAccessor`. |
| **`constraints/iam.automaticIamGrantsForDefaultServiceAccounts`** | **NO relaxation required** | Provisions dedicated least-privilege Runtime (`okf-workbench`) and Cloud Build (`okf-cloudbuild`) Service Accounts with explicit IAM bindings instead of relying on default SA Editor roles. |
| **`constraints/compute.vmExternalIpAccess`** | **NO relaxation required** | Uses fully serverless **Cloud Run** (Direct VPC Egress) + **Cloud Spanner** + **Vertex AI** — zero Compute Engine VMs created. |
| **`constraints/compute.requireShieldedVm`** | **NO relaxation required** | No GCE VMs required. |

---

## 9. Costs & Cost-Saving Tips {#costs}

### Approximate Cost Estimate (`asia-southeast1`)

| Component | Idle Cost (Per Day) | Active Demo Day | Notes |
| :--- | :---: | :---: | :--- |
| **Cloud Spanner Enterprise** (`100 PU`) | **~$5.50 / day** | **~$5.50 / day** | Largest fixed cost (Enterprise edition enables Property Graph + ANN Vector Index + `ML.PREDICT`). |
| **Cloud Run Service (`okf-engineering-workbench`)** | **$0.00 / day** | **~$0.50 – $1.50** | Configured with `min-instances=0` (scales to zero when idle). |
| **Cloud Run Job (`okf-pipeline-job`)** | **$0.00 / day** | **~$1.00 – $2.00** | Pay-per-second only while batch extraction or sync runs. |
| **Vertex AI Gemini 4 & `text-embedding-005`** | **$0.00 / day** | **~$1 – $3** *(querying)*<br>**~$0** *(pre-seeded Click-To-Deploy)* | Pre-extracted bundle + SHA-256 vision cache avoids ~$10–$18 cold extraction cost. |
| **Cloud Storage + Knowledge Catalog** | **< $0.10 / day** | **< $0.20 / day** | Raw PDFs + `.md` bundles + cached vision outputs are `< 100 MB` total. |
| **Estimated Total** | **~$5.60 / day** | **~$7 – $10 / day** *(steady-state demos)* | Click-To-Deploy starts fully pre-seeded at zero vision token cost. |

### Cost-Saving Tips
- **Reuse the GCS Vision Cache:** Never delete `gs://<bucket>/cache/multimodal_v8/` unless you explicitly want to re-run Gemini 4 Vision from scratch—cached sheets cost $0 to re-extract.
- **Keep `min-instances=0`** on Cloud Run so compute drops to $0 between customer meetings.
- **Tear Down Between Engagements:** Cloud Spanner (`100 PU`) accounts for ~95% of idle cost. Delete the Click-To-Deploy project in [Cloud Resource Manager](https://console.cloud.google.com/cloud-resource-manager) (under `Argolis-click-to-deploy`) or run `terraform destroy` when finished—re-deploying takes only ~15 minutes.

---

## 10. Qwiklabs & Learning Resources {#qwiklabs}

To build deeper hands-on familiarity with the Google Cloud technologies powering this demo:
1. **Cloud Spanner & Spanner Graph:** [Cloud Spanner: Qwik Start](https://www.cloudskillsboost.google/) & [Spanner Graph Documentation](https://cloud.google.com/spanner/docs/graph/overview)
2. **Google Agent Development Kit (ADK) & Vertex AI:** [Build Multi-Agent Systems with ADK](https://google.github.io/adk-docs/) & [Vertex AI Gemini Multimodal Documentation](https://cloud.google.com/vertex-ai/generative-ai/docs/multimodal/overview)
3. **Google Cloud Run Services & Jobs:** [Cloud Run Quickstarts](https://cloud.google.com/run/docs/quickstarts)
4. **Knowledge Catalog (Dataplex Universal Catalog) & Data Lineage:** [Dataplex Universal Catalog Overview](https://cloud.google.com/dataplex/docs/catalog-overview)

---

## 11. Feedback, Summary & Demo Release Notes {#feedback}

### Feedback
Comments and feedback are always welcome and help improve this demo for customer engagements!
- Use the **Feedback** button on **[go/demos/demo/2403](https://demospace.corp.goog/demo/2403)** and mention **"Plant Engineering Knowledge Graph (Demo 2403)"** along with suggestions on Click-To-Deploy, new document types, Spanner queries, or talk track improvements.

### Summary
> *"As you've seen in under seven minutes, Google Cloud makes it practical to turn a plant's hardest unstructured engineering assets—scanned P&IDs, 84-page inspection manuals, and safety standards—into a single, governed Cloud Spanner Knowledge Graph. By combining **Gemini 4's** 300-DPI multimodal vision, **Google Cloud Knowledge Catalog's** governance and 3-stage lineage, **Cloud Spanner's** unified ISO GQL + Full-Text + Native Vector Hybrid Search, and **Google ADK's** natural-language agents, process and safety engineers get instant maintenance blast-radius analysis, automatic conflict detection, and 5-stage HAZOP risk assessments backed 100% by verifiable PDF citations."*

### Demo Release Notes

| Date | Version | Notes |
| :--- | :---: | :--- |
| **Dec 4, 2026** | **v2.7** | **Live Digital Twin (3rd Workbench Tab) & Spanner `ML.PREDICT` Tier 2:** Added 100% dynamic Spanner-to-Twin ISA-101 2D P&ID compiler (`unified_web/twin/`), A+C hybrid multi-user telemetry engine (`SIMULATED` + `POST /api/twin/telemetry` SCADA/Pub/Sub push), 4 additive finite-TTL Spanner tables (`TwinSensorRules`, `TwinControlState`, `TwinTelemetrySamples` w/ Stored `GENERATED tier1_breach`, `TwinAlarmEvents`), 4th Dataplex Universal Catalog entry (`okf-spanner-digital-twin-telemetry`) + 3rd OpenLineage hop, native Cloud Spanner `ML.PREDICT(MODEL OkfTwinAnomalyModel, ...)` joined with `TwinSensorRules` (`gemini-4-hydrogen` @ `locations/global`), Read-Only Gemini 4 ADK RCA (`MEDIUM` → `LOW` failover, SAIF 2.0 `DMS` & XML-hardened prompt fencing), What-If 2-hop isolation blast radius, live editable Spanner rules (`Equipment Details`), click-alarm-to-focus, and Click-to-Deploy/Terraform/deploy.sh wiring. |
| **Nov 30, 2026** | **v2.6** | **Industrial Blueprint UI & Extractor Hardening:** Launched Crisp Light Industrial Blueprint default (`data-theme="light"`) with persisted **`🌙 Dark Blueprint`** toggle, **`Knowledge Graph & Query`** default landing tab, flattened 2-tab color-coded **`OKF Plant Registry`** (`Equipment` \| `Concepts`), unified 6 node-type-aware **`⚡ Demo Queries ▾`** with portable dynamic auto-focus, interactive **`Topology` / `Flow Trace` / `Blast Radius`** SVG graph overlays + working edge filters & legend, and zero-reload on-demand GCS `.md` auto-hydration. Hardened extraction pipeline with `360 s` ADK timeout, deterministic 20-page Map-Reduce slicing (100% coverage on 100–500+ page PDFs), post-Vision `< 5 ms` bundle auto-matching, `max_llm_calls=25` SAIF `DMS` cap, interactive `Cancel` + `> 40`-page Batch Job advisory banner, and SSE `include_thoughts=True` + `gemini-4-hydrogen (LOW)` 504 fallback across both Vision and ADK synthesis. |
| **Nov 27, 2026** | **v2.5** | Verified single-pass cold-start deployment of the official Cloud Demo Platform C2D modular Terraform layout (`org_policy/` + `demo/terraform/terraform-modules/*`) on `test-kg-02`; restructured Demo Guide into a live-verified 5–7 minute end-to-end script spanning **Unified Workbench App (`Extractor Studio` + `Query Agent`)**, **Knowledge Catalog (Dataplex Console)**, and **Cloud Spanner Studio** (Visual ISO GQL Blast Radius + Graph-Scoped `ML.PREDICT` Hybrid RRF Search), and added the **`go/demos` Click-To-Deploy UI** walkthrough. |
| **Nov 24, 2026** | **v2.4** | Added turnkey Argolis **`/click-to-deploy/`** Terraform suite with bundled pre-extracted OKF `.md` seed archive (`335` files) + vision cache (`67` sheets) and automated `okf-pipeline-job` (`JOB_MODE=sync`) Spanner/Dataplex pre-population; enforced **Cloud Run Native IAP (`iap_enabled = true`)** with dynamic deployer Argolis org-domain binding (`domain:<org-domain>`, zero hardcoded user/org, zero `allUsers`); migrated repository to Cloud GTM GitHub (`cloud-gtm/2403-...`). |
| **Nov 21, 2026** | **v2.3** | Added 6-path multi-format extractor (FlateDecode XObject lossless extraction, 300-DPI `pdftoppm`, 7-PNG 3×2 bridge tiling, OOXML Excel/CSV/Word), empty-stream guard + `gemini-4-hydrogen (thinking_level=LOW)` vision failover, native Spanner `ML.PREDICT` SELECT + batch update, deduplicated Dataplex PDF provenance, persistent GCS Cloud Run Job drawer, dynamic node-aware HAZOP Pre-/Post-Mitigation Risk Matrix prompts, and direct Upload modal. |
| **Nov 20, 2026** | **v2.0** | Unified 2-Tab Engineering Workbench (`okf-engineering-workbench`) combining Query Agent + Extractor Studio, 24-hour Cloud Run Batch Job (`okf-pipeline-job`), selectable Gemini 4 models (`carbon`, `hydrogen`, `argon`, `neon`), Spanner Enterprise ANN Vector Index (`idx_okf_chunks_vec`), and MOC/ECN change-control lifecycle (`MOC_AUTHORITY` / `PENDING_REDRAFT`). |
| **Sep 2026** | **v1.0** | Initial release of dual-agent OKF v0.2 Extracter Agent and Spanner Graph-RAG Query Agent with Dataplex Universal Catalog integration. |
