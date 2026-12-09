#!/usr/bin/env python3
"""
Envio diário do versículo com paisagem para um contato do BotConversa.

Roda no GitHub Actions (ver .github/workflows/versiculo-diario.yml):
  1. Escolhe um versículo inédito (bancos geral + salmos; nas datas
     religiosas, usa o banco da data).
  2. Gera a paisagem pela API de imagens da OpenAI.
  3. Compõe a imagem final com o mesmo layout do app (core.py).
  4. Publica a imagem neste repositório (pasta posts/), que gera uma URL pública.
  5. Espera até o horário de envio (padrão 07:00, horário de Brasília).
  6. Envia a imagem ao contato pela API do BotConversa.
  7. Registra o versículo em usados_envio.txt e faz commit.

Se a geração da imagem falhar, envia o versículo só em texto, para o
contato não ficar sem a mensagem do dia. O disparo automático só envia imagem e respeita o limite validado antes do gatilho.

Variáveis de ambiente (cadastradas como Secrets do repositório):
  OPENAI_API_KEY             chave da OpenAI
  BOTCONVERSA_API_KEY        chave do bloco API em Configurações > Geral > Integrações
  BOTCONVERSA_SUBSCRIBER_ID  id do contato no BotConversa
Opcionais (Variables do repositório):
  OPENAI_IMAGE_MODEL         modelo de imagem (padrão: gpt-image-2.5-flare)
  OPENAI_IMAGE_QUALITY       low, medium ou high (padrão: medium)
  HORARIO_ENVIO              HH:MM em horário de Brasília (padrão: 07:00)
  MENSAGEM_TEXTO             texto enviado logo depois da imagem (padrão: nenhum)
Teste manual (Run workflow > "ID do contato para teste"):
  TESTE_SUBSCRIBER_ID        envia para este contato na hora, sem registrar nada
"""

import base64
import io
import json
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

import core

REPO_DIR = Path(__file__).resolve().parent
POSTS_DIR = REPO_DIR / "posts"
USADOS = REPO_DIR / "usados_envio.txt"
GATILHO = REPO_DIR / "manual" / "disparar.txt"
PREFIXO_AUTO = "AUTO_JANELA_ATE="
BRT = timezone(timedelta(hours=-3))  # Brasil sem horário de verão desde 2019
API_BASE = "https://backend.botconversa.com.br/api/v1/webhook"
MODELOS_RESERVA = ["gpt-image-2.5-flare", "gpt-image-1.5", "gpt-image-2"]
DIAS_GUARDAR_IMAGENS = 30


def log(msg: str) -> None:
    print(f"[{datetime.now(BRT):%H:%M:%S}] {msg}", flush=True)


def env(nome: str, padrao: str | None = None, obrigatoria: bool = False) -> str:
    valor = (os.environ.get(nome) or "").strip()
    if not valor:
        if obrigatoria:
            sys.exit(f"ERRO: variável {nome} não definida (cadastre em Settings > Secrets).")
        return padrao or ""
    return valor


# ---------------------------------------------------------------------------
# Escolha do versículo
# ---------------------------------------------------------------------------
def ler_usados() -> set[str]:
    if not USADOS.exists():
        return set()
    return {l.strip() for l in USADOS.read_text(encoding="utf-8").splitlines() if l.strip()}


def escolher_versiculo(hoje) -> tuple[dict, bool]:
    """Retorna (versículo, conta_como_usado)."""
    data_religiosa = core.detectar_data_religiosa(hoje)
    if data_religiosa:
        opcoes = core.obter_versiculos_data_religiosa(data_religiosa)
        if opcoes:
            log(f"Data religiosa: {data_religiosa}")
            return random.choice(opcoes), False

    banco = core.parse_verses() + core.parse_salmos()
    usados = ler_usados()
    ineditos = [v for v in banco if v["referencia"] not in usados]
    if not ineditos:
        log("Todos os versículos do banco já foram enviados. Recomeçando o ciclo.")
        USADOS.write_text("", encoding="utf-8")
        ineditos = banco
    return random.choice(ineditos), True


# ---------------------------------------------------------------------------
# Imagem
# ---------------------------------------------------------------------------
def gerar_paisagem(prompt: str) -> Image.Image:
    from openai import OpenAI

    client = OpenAI(api_key=env("OPENAI_API_KEY", obrigatoria=True))
    qualidade = env("OPENAI_IMAGE_QUALITY", "medium")
    modelos = [env("OPENAI_IMAGE_MODEL", MODELOS_RESERVA[0])]
    modelos += [m for m in MODELOS_RESERVA if m not in modelos]

    erros = []
    for modelo in modelos:
        try:
            log(f"Gerando paisagem com {modelo} ({qualidade})...")
            resp = client.images.generate(
                model=modelo, prompt=prompt, size="1024x1024", quality=qualidade, n=1
            )
            dado = resp.data[0]
            if getattr(dado, "b64_json", None):
                return Image.open(io.BytesIO(base64.b64decode(dado.b64_json))).convert("RGB")
            if getattr(dado, "url", None):
                with urllib.request.urlopen(dado.url, timeout=120) as r:
                    return Image.open(io.BytesIO(r.read())).convert("RGB")
            raise RuntimeError("a API não retornou imagem")
        except Exception as e:  # tenta o próximo modelo
            erros.append(f"{modelo}: {e}")
            log(f"Falhou com {modelo}: {e}")
    raise RuntimeError("Nenhum modelo de imagem funcionou.\n" + "\n".join(erros))


def montar_imagem(verso: dict, destino: Path) -> str:
    nome_paisagem, prompt = core.escolher_prompt()
    log(f"Paisagem: {nome_paisagem}")
    fundo = gerar_paisagem(prompt)
    core.compor_imagem(
        fundo,
        core.quebrar_linhas(verso["texto"]),
        verso["referencia"],
        str(destino),
        cor_caixa=core.cor_caixa_automatica(fundo),
    )
    return nome_paisagem


# ---------------------------------------------------------------------------
# Git
# ---------------------------------------------------------------------------
def git(*args: str) -> None:
    subprocess.run(["git", *args], cwd=REPO_DIR, check=True)


def publicar(mensagem: str) -> None:
    git("config", "user.name", "versiculo-diario[bot]")
    git("config", "user.email", "versiculo-diario@users.noreply.github.com")
    git("add", "-A", "posts", "usados_envio.txt")
    if (REPO_DIR / "logs").exists():
        git("add", "-A", "logs")
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=REPO_DIR).returncode == 0:
        return
    git("commit", "-m", mensagem)
    git("push")


def limpar_imagens_antigas(hoje) -> None:
    limite = hoje - timedelta(days=DIAS_GUARDAR_IMAGENS)
    for arq in POSTS_DIR.glob("*.jpg"):
        try:
            if datetime.strptime(arq.stem.removeprefix("teste_")[:10], "%Y-%m-%d").date() < limite:
                arq.unlink()
        except ValueError:
            pass


def url_publica(arquivo: Path) -> str:
    repo = env("GITHUB_REPOSITORY", obrigatoria=True)
    ramo = env("GITHUB_REF_NAME", "main")
    rel = arquivo.relative_to(REPO_DIR).as_posix()
    return f"https://raw.githubusercontent.com/{repo}/{ramo}/{rel}"


def aguardar_url(url: str, tentativas: int = 12) -> None:
    for _ in range(tentativas):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=20) as r:
                if r.status == 200:
                    return
        except urllib.error.URLError:
            pass
        time.sleep(5)
    log("Aviso: a URL da imagem ainda não respondeu; tentando enviar mesmo assim.")


# ---------------------------------------------------------------------------
# BotConversa
# ---------------------------------------------------------------------------
def enviar(tipo: str, valor: str) -> None:
    sid = env("TESTE_SUBSCRIBER_ID") or env("BOTCONVERSA_SUBSCRIBER_ID", obrigatoria=True)
    corpo = json.dumps({"type": tipo, "value": valor}).encode("utf-8")
    req = urllib.request.Request(
        f"{API_BASE}/subscriber/{sid}/send_message/",
        data=corpo,
        method="POST",
        headers={
            "API-KEY": env("BOTCONVERSA_API_KEY", obrigatoria=True),
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            log(f"BotConversa respondeu HTTP {r.status}.")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"BotConversa recusou o envio (HTTP {e.code}).") from None


def registrar_erro(erro: Exception) -> None:
    """Grava o último erro em logs/ultimo_erro.txt (sem chaves) para diagnóstico."""
    import re
    texto = re.sub(r"sk-[A-Za-z0-9_\-*]+", "sk-***", str(erro))
    pasta = REPO_DIR / "logs"
    pasta.mkdir(exist_ok=True)
    (pasta / "ultimo_erro.txt").write_text(
        f"{datetime.now(BRT):%d/%m/%Y %H:%M:%S}\n{type(erro).__name__}: {texto}\n", encoding="utf-8"
    )
    try:
        publicar("Registro de erro da geração de imagem")
    except Exception as e:
        log(f"Não foi possível publicar o registro de erro: {e}")


def aguardar_horario(agora: datetime) -> None:
    if "--agora" in sys.argv or env("TESTE_SUBSCRIBER_ID"):
        return
    hh, mm = (int(x) for x in env("HORARIO_ENVIO", "07:00").split(":"))
    alvo = agora.replace(hour=hh, minute=mm, second=0, microsecond=0)
    espera = (alvo - datetime.now(BRT)).total_seconds()
    if 0 < espera <= 3 * 3600:
        log(f"Aguardando {int(espera // 60)} min até {alvo:%H:%M}...")
        time.sleep(espera)


# ---------------------------------------------------------------------------
def limite_automatico() -> datetime | None:
    if env("GITHUB_EVENT_NAME") != "push" or not GATILHO.exists():
        return None
    gatilho = GATILHO.read_text(encoding="utf-8").strip()
    if not gatilho.startswith(PREFIXO_AUTO):
        return None
    limite = datetime.fromisoformat(gatilho.removeprefix(PREFIXO_AUTO))
    if limite.utcoffset() is None:
        raise ValueError("Limite automático sem fuso horário.")
    return limite


def main() -> None:
    agora = datetime.now(BRT)
    hoje = agora.date()
    limite = limite_automatico()
    if limite is not None and not env("TESTE_SUBSCRIBER_ID"):
        log("Envio automático ao contato principal cancelado.")
        return
    if limite is not None and (agora >= limite or agora.hour != 7 or agora.minute >= 15):
        log("Prazo do disparo automático expirado. Nada enviado.")
        return
    POSTS_DIR.mkdir(exist_ok=True)
    teste = bool(env("TESTE_SUBSCRIBER_ID"))
    if teste:
        log(f"MODO TESTE: envio para o contato {env('TESTE_SUBSCRIBER_ID')}, sem registrar como usado.")

    if not teste and any(POSTS_DIR.glob(f"{hoje:%Y-%m-%d}*.enviado")) and "--forcar" not in sys.argv:
        log("O versículo de hoje já foi enviado. Nada a fazer (use --forcar para reenviar).")
        return

    verso, conta = escolher_versiculo(hoje)
    log(f"Versículo: {verso['referencia']}")

    prefixo = "teste_" if teste else ""
    destino = POSTS_DIR / f"{prefixo}{hoje:%Y-%m-%d}_{core.safe_filename(verso['referencia'])}.jpg"
    try:
        montar_imagem(verso, destino)
        publicar(f"Imagem de {hoje:%d/%m/%Y}: {verso['referencia']}")
        url = url_publica(destino)
        aguardar_url(url)
        aguardar_horario(agora)
        if limite is not None and datetime.now(BRT) >= limite:
            log("Prazo do disparo automático expirado antes do envio. Nada enviado.")
            return
        enviar("file", url)
    except Exception as e:
        if limite is not None:
            log("O envio automático da imagem não foi concluído. Sem fallback ou nova tentativa.")
            raise RuntimeError("Disparo automático da imagem não concluído.") from None
        log(f"Imagem indisponível ({e}). Enviando só o texto.")
        registrar_erro(e)
        aguardar_horario(agora)
        enviar("text", f"{verso['texto']}\n\n{verso['referencia']}")

    texto_extra = env("MENSAGEM_TEXTO")
    if texto_extra and limite is None:
        time.sleep(3)
        enviar("text", texto_extra)

    if teste:
        log("Teste concluído (nada foi registrado).")
        return

    if conta:
        with USADOS.open("a", encoding="utf-8") as f:
            f.write(verso["referencia"] + "\n")
    (POSTS_DIR / f"{hoje:%Y-%m-%d}.enviado").write_text(verso["referencia"], encoding="utf-8")
    limpar_imagens_antigas(hoje)
    publicar(f"Enviado em {hoje:%d/%m/%Y}: {verso['referencia']}")
    log("Concluído.")


if __name__ == "__main__":
    main()
