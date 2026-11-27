# Setup

About 15 minutes. You need a computer you control (Windows, macOS or Linux), not a shared one.

## 1. What to install

| Tool | Why | Get it |
|---|---|---|
| Python 3.11 or newer | Runs the analysis scripts and the agent | python.org |
| Claude Code, signed in to your Claude plan (Pro or Max) | The agent thinks on your plan. No API key is needed or used. | claude.com/claude-code |
| Git (optional) | To keep your own changes to the agent under version control | git-scm.com |

The agent uses your Claude plan through the Claude Agent SDK. When it starts it removes any `ANTHROPIC_API_KEY` from its
own environment, so it cannot bill an API account by mistake. Each run's log records the sign-in it used
(`"apiKeySource": "none"` means your plan).

## 2. Install

Unzip the pack into an empty folder, open a terminal in it, and run:

```bash
python -m venv .venv
# Windows:   .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev,agent]"
python -m pytest core/test -q        # every test should pass
```

## 3. Keys (all optional except Meta)

Keys live in one file, `clients/<brand>/.env`, which git ignores. Copy `.env.example` to `.env` and fill in only what
you use. Never paste a key into a chat, a ticket or a document.

| Key | What it turns on | Without it |
|---|---|---|
| `META_ACCESS_TOKEN` | Pulling your ad account history (read-only token: see PERMISSIONS.md) | You can pull through Claude's Meta Ads connector instead, or export from Ads Manager |
| `GEMINI_API_KEY` | Labelling every ad image and video (hook, angle, format, who is shown) and mapping each video's script; meaning-based search of the playbook | Creative analysis uses Meta's numbers and your ad text only; playbook search uses words only |

## 4. Make your brand folder

```bash
python -m core.pack init my-brand --store shopify      # or woocommerce, magento, custom
```

This makes `clients/my-brand/` with a blank brand brain, input templates and a settings file. Then follow
[ONBOARDING.md](ONBOARDING.md) to fill it in your brand's branding, and [PERMISSIONS.md](PERMISSIONS.md) to connect Meta.

## 5. Check it

```bash
python -m core.pack doctor my-brand
```

It lists every data source as present, a fallback or missing, what each gap costs, and which settings are still at the
pack default. It never prints a key, only whether one was found.

## If something goes wrong

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError` | The virtual environment is not active, or `pip install -e ".[dev,agent]"` did not finish |
| The agent says it cannot sign in | Run `claude` once in a terminal and sign in to your plan |
| `UnicodeEncodeError` on Windows | Set `PYTHONIOENCODING=utf-8` in the terminal before running |
| Doctor says Meta data is missing | Pull it (PERMISSIONS.md, step 6) |
