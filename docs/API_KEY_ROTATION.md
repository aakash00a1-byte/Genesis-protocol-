# API Key Rotation Guide

## Keys Used by Gluten OS

| Variable | Required | Regeneration Link |
|----------|----------|-------------------|
| GROQ_API_KEY | Yes | https://console.groq.com/keys |
| TELEGRAM_BOT_TOKEN | No | https://t.me/BotFather → /revoke |
| REDIS_PASSWORD | No | Via Redis provider dashboard |

## Rotation Steps

1. Generate new key from provider dashboard
2. Update the HF Space secret (Settings → Variables and secrets)
3. Click Redeploy
4. Verify with `curl https://genesisno-genesis-automaton.hf.space/api/debug`

## Environment Variables Reference

| Variable | Default | Description |
|----------|---------|-------------|
| GROQ_API_KEY | - | Required: Groq API key |
| GROQ_MODEL | openai/gpt-oss-120b | Model name (see the Groq deprecation note in `AGENTS.md`) |
| CHROMA_DB_PATH | ./data/chroma_db | Vector DB path |
| REDIS_HOST | localhost | Redis host |
| REDIS_PORT | 6379 | Redis port |
| REDIS_PASSWORD | - | Redis password |
