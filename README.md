# Gluten OS

**Autonomous Multimodal AI Agent with Telegram Interface**

![Version](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fgenesisno-genesis-automaton.hf.space%2Fapi%2Fversion&query=%24.version&label=version&color=blue)
![Python](https://img.shields.io/badge/python-3.11+-green)
![License](https://img.shields.io/badge/license-MIT-green)

## Overview

Gluten OS is an autonomous AI agent system that processes text, voice, and image inputs through an intelligent multi-provider AI fallback chain. It provides a Telegram interface for seamless communication with persistent conversation memory.

The entity is **GLUTEN** (nickname **Gluten**). It evolved from earlier named forms, and the lineage is part of the identity:

```
GENESIS  ->  GLUTTONY  ->  GLUTEN
```

`GENESIS` was the protocol layer, `GLUTTONY` the entity that grew out of it, and
`GLUTEN` is the current form. `genesis_protocol/gluten/identity.py` is the single
source of truth; the historical import paths still work as back-compat shims.

## Features

- **Multi-Provider AI**: Groq → OpenAI → Gemini → HuggingFace with automatic fallback
- **Memory System**: Redis cache + ChromaDB vector store for semantic search
- **Voice Processing**: Speech-to-text and text-to-speech synthesis
- **Image Analysis**: Vision-based image understanding and OCR
- **Real-time Search**: Tavily web search integration
- **Telegram Bot**: Native messaging, voice notes, and image support
- **Streamlit Dashboard**: Monitor usage and manage conversations

## Quick Start

### Prerequisites

- Python 3.11+
- Telegram Bot Token
- API keys for AI providers (at least one)

### Installation

```bash
git clone https://github.com/aakash00a1-byte/Genesis-protocol-.git
cd Genesis-protocol-
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your API keys
python src/main.py
```

## Configuration

Copy `.env.example` to `.env` and configure the required provider credentials.

## Commands

| Command | Description |
|---------|-------------|
| `/start` | Start the bot |
| `/help` | Show help message |
| `/settings` | Configure settings |
| `/stats` | View usage statistics |
| `/reset` | Clear conversation history |
| `/model <provider>` | Switch AI provider (groq/openai/gemini) |

## Project Structure

- `genesis_protocol/` — core agent and integrations
- `web/` — web application and API
- `android/` — native Android client
- `tests/` — automated tests
- `docs/` — documentation
- `scripts/` — maintenance and deployment scripts

## Deployment

The production deployment is managed through the Hugging Face Space mirror workflow in `.github/workflows/deploy-space.yml`. GitHub Actions runs CI and mirrors the approved `main` branch to the Space.

For local development, run the web server with `python web/app.py` and the Telegram bot with `python start_telegram.py` in separate terminals.

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/chat/history` | GET | Get chat history |
| `/api/chat/<id>` | GET | Get specific chat |
| `/api/stats` | GET | Get user statistics |
| `/api/export/chats?format=csv` | GET | Export chats |
| `/api/export/stats` | GET | Export analytics |
| `/api/analytics` | GET | Real-time analytics |

## Provenance

This project originated at
[aakash00a1-byte/Genesis-protocol-](https://github.com/aakash00a1-byte/Genesis-protocol-).
First commit `7aed1f94`, 2026-08-08; the repository dates from 2026-06-09. The
public history is the record of authorship. See [AUTHORS](AUTHORS) and
[NOTICE](NOTICE).

It is not a trained model: reasoning comes from third-party models through their
APIs. What lives here is the harness around them.

## License

MIT License - See [LICENSE](LICENSE) for details.

---

**Built with ❤️ by Gluten OS Team**
