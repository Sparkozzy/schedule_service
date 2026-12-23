import pytest
import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch, AsyncMock
from fastapi.testclient import TestClient

# Mock das variáveis de ambiente e dependências antes do import
with patch.dict("os.environ", {
    "SUPABASE_MASTER_URL": "https://master.supabase.co",
    "SUPABASE_MASTER_SERVICE_KEY": "master-key",
    "REDIS_URL": "redis://localhost:6379/0",
    "API_BEARER_TOKEN": "test-token"
}):
    # Importar sob contexto mockado
    from config import settings, get_supabase_client, get_client_config
    from main import app
    from utils.datetime_helpers import parse_iso_to_br, is_dia_util, get_dia_semana_pt
    from worker import schedule_appointment_job

client = TestClient(app)

# 1. Testes de Datetime Helpers
def test_timezone_conversion():
    # ISO 8601 em UTC
    utc_str = "2026-06-18T18:00:00Z"
    br_dt = parse_iso_to_br(utc_str)
    # UTC 18:00 é 15:00 em Brasília (UTC-3)
    assert br_dt.hour == 15
    assert br_dt.minute == 0
    assert str(br_dt.tzinfo) == "America/Sao_Paulo"

def test_dia_util():
    # 18/06/2026 é uma quinta-feira (dia útil)
    dt_util = datetime(2026, 6, 18, 12, 0, tzinfo=timezone.utc)
    assert is_dia_util(dt_util) is True
    assert get_dia_semana_pt(parse_iso_to_br(dt_util)) == "quinta-feira"
    
    # 21/06/2026 é um domingo (final de semana)
    dt_fim_semana = datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc)
    assert is_dia_util(dt_fim_semana) is False

# 2. Testes de Configuração e Cache Multi-Tenant
@pytest.mark.asyncio
@patch("config.get_supabase_master")
async def test_get_client_config_and_cache_ttl(mock_get_master):
    import config as cfg
    cfg._client_config_cache.clear()
    mock_master = MagicMock()
    mock_get_master.return_value = mock_master
    mock_master.table().select().eq().maybe_single().execute = AsyncMock(return_value=MagicMock(
        data={
            "client_id": "cliente-teste",
            "supabase_url": "https://teste.supabase.co",
            "supabase_service_key": "service-key",
            "supabase_anon_key": "anon-key",
            "google_calendar_id": "cal-id-123",
            "zapi_security_token": "mock-sec-token"
        }
    ))

    config1 = await get_client_config("cliente-teste")
    config2 = await get_client_config("cliente-teste")
    assert config1["client_id"] == "cliente-teste"
    assert config2["google_calendar_id"] == "cal-id-123"
    # Segunda chamada deve vir do cache TTL sem bater no Master
    assert mock_master.table().select().eq().maybe_single().execute.await_count == 1


@pytest.mark.asyncio
@patch("config.get_supabase_master")
async def test_get_client_config_stale_on_error(mock_get_master):
    import config as cfg
    cfg._client_config_cache.clear()
    mock_master = MagicMock()
    mock_get_master.return_value = mock_master
    mock_master.table().select().eq().maybe_single().execute = AsyncMock(return_value=MagicMock(
        data={
            "client_id": "cliente-stale",
            "supabase_url": "https://stale.supabase.co",
            "supabase_service_key": "service-key",
            "supabase_anon_key": "anon-key",
            "google_calendar_id": "cal-stale"
        }
    ))
    first = await get_client_config("cliente-stale")
    assert first["google_calendar_id"] == "cal-stale"

    # Força expiração do TTL e simula timeout no Master
    cfg._client_config_cache["cliente-stale"] = (0.0, first)
    mock_master.table().select().eq().maybe_single().execute = AsyncMock(
        side_effect=httpx.ConnectTimeout("timeout")
    )
    fallback = await get_client_config("cliente-stale")
    assert fallback["google_calendar_id"] == "cal-stale"


@pytest.mark.asyncio
@patch("config.acreate_client")
@patch("config.get_client_config")
async def test_get_supabase_client_invalidates_on_url_change(mock_cfg, mock_acreate):
    import config as cfg
    cfg._supabase_client_cache.clear()
    client_v1 = MagicMock()
    client_v2 = MagicMock()
    mock_acreate.side_effect = [client_v1, client_v2]

    mock_cfg.return_value = {
        "supabase_url": "https://v1.supabase.co",
        "supabase_service_key": "key-1",
        "supabase_anon_key": "anon-1"
    }
    res1 = await get_supabase_client("cliente-inv")
    assert res1 is client_v1

    mock_cfg.return_value = {
        "supabase_url": "https://v2.supabase.co",
        "supabase_service_key": "key-1",
        "supabase_anon_key": "anon-1"
    }
    res2 = await get_supabase_client("cliente-inv")
    assert res2 is client_v2
    assert mock_acreate.await_count == 2

# 3. Testes dos Endpoints FastAPI
@patch("main.get_client_config")
@patch("main.get_supabase_client")
@patch("main.redis_pool")
def test_schedule_endpoint_unauthorized(mock_redis, mock_sub, mock_config):
    response = client.post("/webhook/schedule", json={})
    assert response.status_code == 401

@patch("main.get_client_config")
@patch("main.get_supabase_client")
@patch("main.redis_pool")
def test_schedule_endpoint_authorized(mock_redis, mock_sub, mock_config):
    mock_config.return_value = {"google_calendar_id": "cal-id-123"}
    
    # Mock do cliente Supabase e da inserção de rastreabilidade
    mock_supabase_instance = MagicMock()
    mock_sub.return_value = mock_supabase_instance
    mock_supabase_instance.table().insert().execute = AsyncMock(return_value=MagicMock(data=[{"id": str(uuid.uuid4())}]))
    
    # Mock do enfileiramento ARQ
    mock_redis.enqueue_job = AsyncMock()

    payload = {
        "client_id": "cliente-teste",
        "nome": "João da Silva",
        "email": "joao@example.com",
        "numero": "+5548996027108",
        "canal": "whats",
        "data_agendamento": "2026-06-18T18:00:00-03:00",
        "resumo": "Desafios de automação",
        "titulo": "Reunião de Alinhamento",
        "agent_id": "agent_teste_123"
    }

    response = client.post(
        "/webhook/schedule",
        headers={"Authorization": f"Bearer {settings.API_BEARER_TOKEN}"},
        json=payload
    )
    
    assert response.status_code == 202
    data = response.json()
    assert data["status"] == "Accepted"
    assert "execution_id" in data
    mock_redis.enqueue_job.assert_called_once()

# 4. Testes de Disponibilidade (Finais de Semana e Feriados)
@patch("utils.availability.get_client_config")
@patch("utils.availability.get_google_calendar_service")
def test_check_availability_weekend(mock_calendar, mock_config):
    mock_config.return_value = {
        "google_calendar_id": "cal-id-123"
    }
    
    # 2026-06-21 é um domingo
    payload = {
        "client_id": "cliente-teste",
        "data_inicial": "2026-06-21T10:00:00-03:00",
        "data_final": "2026-06-21T11:00:00-03:00"
    }
    
    response = client.post(
        "/webhook/check-availability",
        headers={"Authorization": f"Bearer {settings.API_BEARER_TOKEN}"},
        json=payload
    )
    
    assert response.status_code == 200
    data = response.json()
    assert data["disponivel"] is False
    assert len(data["slots"]) == 1
    assert data["slots"][0]["available"] is False
    assert "fim de semana" in data["slots"][0]["reason"]
    
    # Verifica que não chamou a API do Google Calendar para FreeBusy
    mock_calendar.return_value.freebusy.query.assert_not_called()

@patch("utils.availability.get_client_config")
@patch("utils.availability.get_google_calendar_service")
def test_check_availability_holiday(mock_calendar, mock_config):
    mock_config.return_value = {
        "google_calendar_id": "cal-id-123"
    }
    
    # Mock do retorno dos Feriados Nacionais (Google Calendar list events)
    mock_service = MagicMock()
    mock_calendar.return_value = mock_service
    mock_service.events().list().execute.return_value = {
        "items": [
            {
                "summary": "Dia de Teste Fictício",
                "start": {"date": "2026-06-18"}
            }
        ]
    }
    
    # 2026-06-18T10:00:00-03:00 (quinta-feira, mas mockamos como feriado)
    payload = {
        "client_id": "cliente-teste",
        "data_inicial": "2026-06-18T10:00:00-03:00",
        "data_final": "2026-06-18T11:00:00-03:00"
    }
    
    response = client.post(
        "/webhook/check-availability",
        headers={"Authorization": f"Bearer {settings.API_BEARER_TOKEN}"},
        json=payload
    )
    
    assert response.status_code == 200
    data = response.json()
    assert data["disponivel"] is False
    assert len(data["slots"]) == 1
    assert data["slots"][0]["available"] is False
    assert "feriado" in data["slots"][0]["reason"]
    assert "Dia de Teste Fictício" in data["slots"][0]["reason"]
    
    # Verifica que não chamou FreeBusy porque foi bloqueado antes por ser feriado
    mock_service.freebusy.query.assert_not_called()

@patch("utils.availability.get_client_config")
@patch("utils.availability.get_google_calendar_service")
def test_check_availability_available(mock_calendar, mock_config):
    mock_config.return_value = {
        "google_calendar_id": "cal-id-123"
    }
    
    mock_service = MagicMock()
    mock_calendar.return_value = mock_service
    # Sem feriados no período
    mock_service.events().list().execute.return_value = {"items": []}
    # FreeBusy retorna ocupado vazio (significa que está livre)
    mock_service.freebusy().query().execute.return_value = {
        "calendars": {
            "cal-id-123": {
                "busy": []
            }
        }
    }
    
    # 2026-06-18T10:00:00-03:00 (quinta-feira, dia útil, sem feriado)
    payload = {
        "client_id": "cliente-teste",
        "data_inicial": "2026-06-18T10:00:00-03:00",
        "data_final": "2026-06-18T11:00:00-03:00"
    }
    
    response = client.post(
        "/webhook/check-availability",
        headers={"Authorization": f"Bearer {settings.API_BEARER_TOKEN}"},
        json=payload
    )
    
    assert response.status_code == 200
    data = response.json()
    assert data["disponivel"] is True
    assert len(data["slots"]) == 1
    assert data["slots"][0]["available"] is True
    assert data["slots"][0]["reason"] is None
    
    # Verifica que chamou a API FreeBusy pois o dia é útil e sem feriados
    mock_service.freebusy().query.assert_any_call(
        body={
            "timeMin": "2026-06-18T10:00:00-03:00",
            "timeMax": "2026-06-18T11:00:00-03:00",
            "items": [{"id": "cal-id-123"}]
        }
    )

# 5. Testes de Integração com CRM
import httpx
from utils.crm import send_crm_event

@pytest.mark.asyncio
async def test_send_crm_event_skipped():
    # Sem crm_config
    res = await send_crm_event("client-a", {}, None)
    assert res["status"] == "skipped"
    assert "Sem configuração" in res["reason"]

    # crm_type = none
    res = await send_crm_event("client-a", {}, {"crm_type": "none"})
    assert res["status"] == "skipped"

    # crm_type inválido
    with pytest.raises(ValueError, match="não é suportado"):
        await send_crm_event("client-a", {}, {"crm_type": "pipedrive"})

    # webhook_url ausente
    with pytest.raises(ValueError, match="não configurada"):
        await send_crm_event("client-a", {}, {"crm_type": "webhook"})

@pytest.mark.asyncio
@patch("httpx.AsyncClient.post")
async def test_send_crm_event_success(mock_post):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"msg": "received"}
    mock_post.return_value = mock_response

    config = {
        "crm_type": "webhook",
        "webhook_url": "https://webhook.site/test",
        "headers": {"Authorization": "Bearer key"}
    }
    appointment = {
        "nome": "Test Lead",
        "email": "test@lead.com",
        "numero": "+5548996027108",
        "canal": "whats",
        "data_agendamento": "2026-06-18T18:00:00Z"
    }

    res = await send_crm_event("client-a", appointment, config)
    assert res["status"] == "success"
    assert res["status_code"] == 200
    assert res["response"] == {"msg": "received"}
    mock_post.assert_called_once()
    
    kwargs = mock_post.call_args[1]
    assert kwargs["headers"]["Authorization"] == "Bearer key"
    assert kwargs["json"]["lead"]["nome"] == "Test Lead"

@pytest.mark.asyncio
@patch("httpx.AsyncClient.post")
async def test_send_crm_event_error(mock_post):
    mock_response = MagicMock()
    mock_response.status_code = 500
    mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
        "Error", request=MagicMock(), response=mock_response
    )
    mock_post.return_value = mock_response

    config = {
        "crm_type": "webhook",
        "webhook_url": "https://webhook.site/test"
    }
    
    with pytest.raises(httpx.HTTPStatusError):
        await send_crm_event("client-a", {}, config)

@pytest.mark.asyncio
@patch("worker.get_supabase_client")
@patch("worker.get_client_config")
@patch("worker.get_google_calendar_service")
@patch("worker.send_crm_event")
@patch("worker.update_workflow_status")
async def test_schedule_appointment_job_crm_integration(
    mock_update_status, mock_send_crm, mock_calendar, mock_config, mock_supabase
):
    # Setup mocks
    mock_supabase_client = MagicMock()
    mock_supabase.return_value = mock_supabase_client
    
    # Simula resposta do insert/update do Supabase para workflow_step_executions
    mock_supabase_client.table().insert().execute = AsyncMock(return_value=MagicMock(data=[{"id": "step-id-123"}]))
    mock_supabase_client.table().update().execute = AsyncMock(return_value=MagicMock(data=[{"id": "step-id-123"}]))
    mock_supabase_client.table().update().eq().execute = AsyncMock(return_value=MagicMock(data=[{"id": "step-id-123"}]))
    
    mock_config.return_value = {
        "google_calendar_id": "cal-123",
        "zapi_instance_id": None,  # sem whatsapp para simplificar
        "zapi_security_token": None,
        "crm_config": {
            "crm_type": "webhook",
            "webhook_url": "https://crm.test/webhook"
        }
    }
    
    # Mock Google Calendar Event creation
    mock_service = MagicMock()
    mock_calendar.return_value = mock_service
    mock_service.events().insert().execute.return_value = {"id": "event-123", "hangoutLink": "https://meet.com/abc"}
    
    # Mock send_crm_event response
    mock_send_crm.return_value = {"status": "success", "status_code": 200}
    
    appointment_data = {
        "nome": "Lead Teste",
        "email": "lead@teste.com",
        "numero": "+5548996027108",
        "canal": "whats",
        "data_agendamento": "2026-06-18T18:00:00-03:00",
        "resumo": "Quer automação"
    }
    
    # Executa o job do ARQ
    result = await schedule_appointment_job(
        ctx={},
        client_id="cliente-teste",
        execution_id=str(uuid.uuid4()),
        appointment_data=appointment_data
    )
    
    assert result == "Scheduled successfully"
    # Verifica que tentou enviar para o CRM
    mock_send_crm.assert_called_once()
    
    # Verifica que inseriu os registros correspondentes no Supabase
    # Deve conter a chamada do step scheduling_workflow_send_to_crm
    calls = mock_supabase_client.table().insert.call_args_list
    step_names = [call[0][0].get("step_name") for call in calls if call[0] and isinstance(call[0][0], dict)]
    assert "scheduling_workflow_send_to_crm" in step_names



