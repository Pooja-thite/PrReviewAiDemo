# 🤖 AI PR Review — Offline Pull Request Reviewer

An AI-powered Pull Request review tool that runs **locally** using [Ollama](https://ollama.com).  
It reads GitHub PR diffs, analyzes them with a local LLM, and posts structured review comments back to the PR.

---

## Features

| Agent | What it does |
|-------|-------------|
| **Reviewer** | Detects bugs, security issues, performance problems, missing validations, code quality |
| **Summary** | Generates a concise PR summary (overview, key changes, impact) |
| **Risk** | Assesses risk level (low → critical) and suggests tests |

All analysis runs **offline** on your machine — no data leaves your network.

---

## Prerequisites

| Tool | Install |
|------|---------|
| **Python 3.10+** | [python.org](https://www.python.org/downloads/) |
| **Ollama** | [ollama.com/download](https://ollama.com/download) |
| **Git** | [git-scm.com](https://git-scm.com/) |
| **GitHub Token** | [github.com/settings/tokens](https://github.com/settings/tokens) — needs `repo` scope |

---

## Quick Start

### 1. Install Ollama & pull a model

```bash
# Install Ollama (see https://ollama.com/download)
# Then pull the recommended model:
ollama pull deepseek-coder:6.7b

# Or use llama3 instead:
ollama pull llama3
```

### 2. Start Ollama server

```bash
ollama serve
```

### 3. Install Python dependencies

```bash
cd ai-pr-review
pip install -r requirements.txt
```

### 4. Set your GitHub token

```bash
# Windows (cmd)
set GITHUB_TOKEN=ghp_your_token_here

# Windows (PowerShell)
$env:GITHUB_TOKEN = "ghp_your_token_here"

# Linux / macOS
export GITHUB_TOKEN=ghp_your_token_here
```

### 5. Run a review

```bash
# Full review (posts comments to GitHub)
python main.py --repo owner/repo --pr 42

# Dry run (prints to console, does NOT post)
python main.py --repo owner/repo --pr 42 --dry-run

# Use a different model
python main.py --repo owner/repo --pr 42 --model llama3

# Save JSON output
python main.py --repo owner/repo --pr 42 --dry-run --output-json results.json
```

---

## CLI Reference

```
python main.py --help
```

| Flag | Description | Default |
|------|-------------|---------|
| `--repo` | GitHub repo (`owner/repo`) | *required* |
| `--pr` | PR number | *required* |
| `--model` | Ollama model name | `deepseek-coder:6.7b` |
| `--ollama-url` | Ollama server URL | `http://localhost:11434` |
| `--temperature` | LLM temperature | `0.2` |
| `--dry-run` | Print only, don't post | `false` |
| `--skip-review` | Skip code review agent | `false` |
| `--skip-summary` | Skip summary agent | `false` |
| `--skip-risk` | Skip risk agent | `false` |
| `--output-json` | Write results to JSON file | — |
| `-v / --verbose` | Debug logging | `false` |

---

## Project Structure

```
ai-pr-review/
├── agents/
│   ├── reviewer_agent.py    # Per-file code review
│   ├── summary_agent.py     # PR summary generation
│   └── risk_agent.py        # Risk assessment
├── core/
│   ├── diff_extractor.py    # Fetch & parse unified diffs
│   └── ollama_client.py     # Ollama REST API client
├── integrations/
│   └── github_pr.py         # GitHub PR API integration
├── prompts/
│   ├── review_prompt.txt    # Review system prompt
│   ├── summary_prompt.txt   # Summary system prompt
│   └── risk_prompt.txt      # Risk system prompt
├── main.py                  # CLI entry point
├── requirements.txt
└── README.md
```

---

## CI Pipeline Integration

Add to your GitHub Actions workflow:

```yaml
name: AI PR Review

on:
  pull_request:
    types: [opened, synchronize]

jobs:
  ai-review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Install Ollama
        run: curl -fsSL https://ollama.com/install.sh | sh

      - name: Pull model
        run: ollama pull deepseek-coder:6.7b

      - name: Start Ollama
        run: ollama serve &

      - name: Install deps
        run: pip install -r ai-pr-review/requirements.txt

      - name: Run AI Review
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          python ai-pr-review/main.py \
            --repo ${{ github.repository }} \
            --pr ${{ github.event.pull_request.number }}
```

---

## Customization

- **Prompts** — edit files in `prompts/` to adjust analysis focus.
- **Model** — swap to any Ollama-compatible model via `--model`.
- **Chunk size** — adjust `_MAX_CHUNK_CHARS` in `reviewer_agent.py` for larger context windows.

---

## License

This module is part of the PrReviewAiDemo project.
