# Changelog - schedule_service

## [2026-12-10]
- **O que mudou:** Adicionada a função auxiliar `_persist_whatsapp_history` em `mcp_server.py` e chamada após o envio bem-sucedido em `send_whatsapp_message` para registrar/atualizar o lead em `Leads_Mindflow` e inserir a mensagem enviada em `n8n_chat_histories` no Supabase do tenant.
- **Motivo da mudança:** Quando o agente de ligação acionava a tool `send_whatsapp_message` (ex.: cliente Versa `client_id: 9`), a mensagem era enviada via Z-API mas não era registrada em `Leads_Mindflow` nem em `n8n_chat_histories`, fazendo com que o ETL e `/whatsapp/metrics` retornassem zerados.
- **Usuário:** Ryan (via Antigravity)
