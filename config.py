import asyncio
import json
import logging
import os
import threading
import time
from typing import Any, Dict, Optional, Tuple

import httpx
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from pydantic_settings import BaseSettings, SettingsConfigDict
from supabase import AsyncClient, acreate_client
from supabase.lib.client_options import AsyncClientOptions

# Carrega arquivo .env se presente
load_dotenv()

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    REDIS_URL: str = "redis://localhost:6379/0"

    SUPABASE_MASTER_URL: str
    SUPABASE_MASTER_SERVICE_KEY: str

    # Google API Credentials (suporta Service Account JSON bruto ou OAuth2)
    GOOGLE_SERVICE_ACCOUNT_JSON: Optional[str] = None
    GOOGLE_CLIENT_ID: Optional[str] = None
    GOOGLE_CLIENT_SECRET: Optional[str] = None
    GOOGLE_REFRESH_TOKEN: Optional[str] = None
    GOOGLE_SENDER_EMAIL: Optional[str] = "ryanferrari@iatize-ia.com"

    # API Protection
    API_BEARER_TOKEN: str

    # Integração pre_call_processing
    PRE_CALL_PROCESSING_URL: str = "https://call-github.bkpxmb.easypanel.host"
    PRE_CALL_PROCESSING_API_KEY: str = "mf_sk_2026_pre_call_xK9v3Qm7bR4wT1nZ"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()

# Timeouts e cache TTL
SUPABASE_HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
CLIENT_CONFIG_TTL_SECONDS = 120.0

_supabase_master: Optional[AsyncClient] = None
_master_lock: Optional[asyncio.Lock] = None

# Cache de configurações por cliente: client_id -> (expires_monotonic, data)
_client_config_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_client_config_lock: Optional[asyncio.Lock] = None

# Cache de conexões dos Supabases dos Clientes (multi-tenant): cache_key -> (url, key, AsyncClient)
_supabase_client_cache: Dict[str, Tuple[str, str, AsyncClient]] = {}
_supabase_client_lock: Optional[asyncio.Lock] = None


def _build_async_client_options() -> AsyncClientOptions:
    """Cria opções do Supabase AsyncClient com HTTP/1.1 e timeouts curtos (evita stall HTTP/2)."""
    http_client = httpx.AsyncClient(
        http2=False,
        timeout=SUPABASE_HTTP_TIMEOUT,
    )
    return AsyncClientOptions(
        postgrest_client_timeout=SUPABASE_HTTP_TIMEOUT,
        httpx_client=http_client,
    )


async def get_supabase_master() -> AsyncClient:
    """Retorna o singleton AsyncClient do Supabase Master."""
    global _supabase_master, _master_lock
    if _supabase_master is not None:
        return _supabase_master
    if _master_lock is None:
        _master_lock = asyncio.Lock()
    async with _master_lock:
        if _supabase_master is None:
            _supabase_master = await acreate_client(
                settings.SUPABASE_MASTER_URL,
                settings.SUPABASE_MASTER_SERVICE_KEY,
                options=_build_async_client_options(),
            )
    return _supabase_master


async def get_client_config(client_id: str) -> Dict[str, Any]:
    """Busca as credenciais de um cliente na tabela Master client_configurations com cache TTL e stale-on-error."""
    global _client_config_lock
    now = time.monotonic()
    cached = _client_config_cache.get(client_id)
    if cached is not None and now < cached[0]:
        return cached[1]

    if _client_config_lock is None:
        _client_config_lock = asyncio.Lock()

    async with _client_config_lock:
        now = time.monotonic()
        cached = _client_config_cache.get(client_id)
        if cached is not None and now < cached[0]:
            return cached[1]

        try:
            master = await get_supabase_master()
            response = await (
                master.table("client_configurations")
                .select("*")
                .eq("client_id", client_id)
                .maybe_single()
                .execute()
            )
        except Exception as exc:
            if cached is not None:
                logger.warning(
                    "Falha ao atualizar client_configurations para '%s' (%s); usando cache stale.",
                    client_id,
                    type(exc).__name__,
                )
                return cached[1]
            raise

        if response is None or not response.data:
            raise ValueError(f"Configuração para o cliente '{client_id}' não encontrada no Supabase Master.")

        _client_config_cache[client_id] = (time.monotonic() + CLIENT_CONFIG_TTL_SECONDS, response.data)
        return response.data


async def get_supabase_client(client_id: str, use_service_role: bool = True) -> AsyncClient:
    """
    Retorna o AsyncClient Supabase instanciado para o cliente específico.
    Invalida automaticamente se url/key mudarem no Master após expiração do TTL.
    """
    global _supabase_client_lock
    config = await get_client_config(client_id)
    url = config["supabase_url"]
    key = config["supabase_service_key"] if use_service_role else config["supabase_anon_key"]
    cache_key = f"{client_id}_{'service' if use_service_role else 'anon'}"

    cached = _supabase_client_cache.get(cache_key)
    if cached is not None and cached[0] == url and cached[1] == key:
        return cached[2]

    if _supabase_client_lock is None:
        _supabase_client_lock = asyncio.Lock()

    async with _supabase_client_lock:
        cached = _supabase_client_cache.get(cache_key)
        if cached is not None and cached[0] == url and cached[1] == key:
            return cached[2]
        client = await acreate_client(url, key, options=_build_async_client_options())
        _supabase_client_cache[cache_key] = (url, key, client)
        return client


_google_credentials = None
_google_credentials_lock = threading.Lock()


def _get_google_credentials():
    """Carrega e mantém em cache as credenciais do Google Calendar com refresh thread-safe."""
    global _google_credentials
    with _google_credentials_lock:
        if _google_credentials is None:
            scopes = ["https://www.googleapis.com/auth/calendar"]
            creds = None

            if settings.GOOGLE_SERVICE_ACCOUNT_JSON:
                try:
                    info = json.loads(settings.GOOGLE_SERVICE_ACCOUNT_JSON)
                    creds = service_account.Credentials.from_service_account_info(info, scopes=scopes)
                except Exception as e:
                    logger.error("Erro ao carregar credenciais da Service Account do Google: %s", e)

            if not creds and settings.GOOGLE_REFRESH_TOKEN:
                info = {
                    "client_id": settings.GOOGLE_CLIENT_ID,
                    "client_secret": settings.GOOGLE_CLIENT_SECRET,
                    "refresh_token": settings.GOOGLE_REFRESH_TOKEN,
                }
                creds = Credentials.from_authorized_user_info(info, scopes=scopes)

            if not creds:
                raise ValueError("Nenhuma credencial Google Calendar configurada em variáveis de ambiente (.env).")

            _google_credentials = creds

        if _google_credentials.expired and _google_credentials.refresh_token:
            _google_credentials.refresh(Request())

        return _google_credentials


def get_google_calendar_service():
    """
    Cria um client do Google Calendar por chamada usando credenciais cacheadas.
    Evita compartilhamento de httplib2.Http() (não thread-safe) entre threads concorrentes do executor.
    """
    creds = _get_google_credentials()
    return build("calendar", "v3", credentials=creds, cache_discovery=False)
