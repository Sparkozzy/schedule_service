# Changelog - schedule_service

## [2026-12-10]
- **O que mudou:** Adicionada a função auxiliar `_persist_whatsapp_history` em `mcp_server.py` e chamada após o envio bem-sucedido em `send_whatsapp_message` para registrar/atualizar o lead em `Leads_Mindflow` e inserir a mensagem enviada em `n8n_chat_histories` no Supabase do tenant.
- **Motivo da mudança:** Quando o agente de ligação acionava a tool `send_whatsapp_message` (ex.: cliente Versa `client_id: 9`), a mensagem era enviada via Z-API mas não era registrada em `Leads_Mindflow` nem em `n8n_chat_histories`, fazendo com que o ETL e `/whatsapp/metrics` retornassem zerados.
- **Usuário:** Ryan (via Antigravity)

## [2026-12-14] - Padroniza��o de Health Checks (/health/live, /health/ready) e Heartbeat ARQ
- **O que mudou:**
  - Adicionados endpoints padronizados `GET /health/live` e `GET /health/ready` na API FastAPI.
  - Nos servi�os com Worker ARQ, adicionado `cron_job` a cada 30s gravando `worker:heartbeat:<service>` no Redis (TTL 90s).
- **Motivo:** Permitir monitoramento profundo de APIs, Redis e Workers ARQ pelo `mindflow_sentinel`.
- **Usu�rio:** Ryan Ferrari (via Antigravity).

## [2026-12-14] - Observabilidade Sentinela e Healthcheck Real
- **O que mudou:** Adicionado global exception handler (_notify_sentinel) e timeout de 2s nas checagens do /health/ready.
- **Motivo:** Garantir notificação imediata ao Sentinela em erros 500 de entrada e detecção real de indisponibilidade do Redis.
- **Usuário:** Ryan (via Antigravity)
## [2026-12-23] - Supabase Assíncrono, Cache TTL de Configurações e Google Calendar Thread-Safe
- **O que mudou:**
  - `config.py`, `utils/tracing.py`, `utils/availability.py`, `main.py`, `mcp_server.py`, `worker.py`: migrados clientes Supabase Master e Tenants para `acreate_client` / `AsyncClient` (`AsyncClientOptions(postgrest_client_timeout=httpx.Timeout(10.0, connect=5.0))`) com `await` em todas as chamadas `.execute()`.
  - `config.py`: implementado cache em memória com `TTL = 120s`, `asyncio.Lock` e fallback *stale-on-error* em `get_client_config`, além de invalidação automática de `_supabase_client_cache` por mudança de URL/chave.
  - `config.py`: isolado `get_google_calendar_service()` com cache thread-safe apenas das `Credentials` e `build(..., cache_discovery=False)` por execução.
  - `Dockerfile`: adicionado `ENV PYTHONUNBUFFERED=1`.
  - Testes (`test_*.py`): atualizados para mocks assíncronos e adicionados testes de cache TTL, fallback *stale-on-error* e invalidação de cliente (`30 passed`).
- **Motivo:** Eliminar congelamentos do event loop (até 72s) causados por chamadas síncronas ao Supabase dentro do processo único Uvicorn do servidor MCP SSE, que provocavam `httpx.ConnectTimeout` no `whatsapp_general_worker`.
- **Commits:** `fb4817c`, `77239ea`
- **Usuário:** Ryan (via Antigravity)
