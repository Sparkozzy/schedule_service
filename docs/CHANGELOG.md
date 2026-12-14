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

