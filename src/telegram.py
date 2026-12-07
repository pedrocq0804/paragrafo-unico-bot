"""Robô do Telegram: envia pautas e prévias, recebe as aprovações."""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests

from .util import env, log


def configurado() -> bool:
    return bool(env("TELEGRAM_BOT_TOKEN") and env("TELEGRAM_CHAT_ID"))


def _api(metodo: str, arquivos=None, **params):
    """Chama a API do Telegram. Em falha de rede (conexão caída, tempo esgotado), tenta de novo até 3 vezes."""
    token = env("TELEGRAM_BOT_TOKEN")
    url = f"https://api.telegram.org/bot{token}/{metodo}"
    for tentativa in range(3):
        try:
            if arquivos:
                for _, arq, _ in arquivos.values():
                    arq.seek(0)
                resp = requests.post(url, data=params, files=arquivos, timeout=120)
            else:
                resp = requests.post(url, json=params, timeout=60)
            dados = resp.json()
            break
        except (requests.ConnectionError, requests.Timeout) as e:
            if tentativa == 2:
                raise RuntimeError(f"Sem conexão com o Telegram depois de 3 tentativas ({e.__class__.__name__}).") from e
            log(f"Telegram: falha de rede em {metodo} ({e.__class__.__name__}); tentando de novo…")
            time.sleep(3 * (tentativa + 1))
    if not dados.get("ok"):
        raise RuntimeError(f"Telegram {metodo}: {dados}")
    return dados["result"]


def _teclado(botoes: list[list[tuple[str, str]]] | None):
    if not botoes:
        return None
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in linha] for linha in botoes]}


def enviar_texto(texto: str, botoes=None, responder_a: int | None = None) -> int:
    params = {"chat_id": env("TELEGRAM_CHAT_ID"), "text": texto[:4000], "parse_mode": "HTML",
              "disable_web_page_preview": True}
    if botoes:
        params["reply_markup"] = _teclado(botoes)
    if responder_a:
        params["reply_to_message_id"] = responder_a
    return _api("sendMessage", **params)["message_id"]


def enviar_album(imagens: list[Path], legenda: str = "") -> int:
    midia, arquivos = [], {}
    for i, img in enumerate(imagens[:10]):
        nome = f"f{i}"
        arquivos[nome] = (img.name, open(img, "rb"), "image/png")
        item = {"type": "photo", "media": f"attach://{nome}"}
        if i == 0 and legenda:
            item["caption"] = legenda[:1000]
        midia.append(item)
    try:
        res = _api("sendMediaGroup", arquivos=arquivos, chat_id=env("TELEGRAM_CHAT_ID"), media=json.dumps(midia))
    finally:
        for _, f, _ in arquivos.values():
            f.close()
    return res[0]["message_id"]


def responder_botao(callback_id: str, texto: str = "") -> None:
    try:
        _api("answerCallbackQuery", callback_query_id=callback_id, text=texto[:190])
    except Exception as e:  # noqa: BLE001
        log(f"Telegram: não consegui responder o botão ({e})")


def tirar_botoes(message_id: int) -> None:
    try:
        _api("editMessageReplyMarkup", chat_id=env("TELEGRAM_CHAT_ID"), message_id=message_id,
             reply_markup={"inline_keyboard": []})
    except Exception:  # noqa: BLE001
        pass


def novidades(offset: int, espera: int = 0) -> tuple[list[dict], int]:
    """Busca mensagens e cliques novos, só do chat autorizado. Devolve (novidades, próximo offset).
    Com espera > 0, fica até esse número de segundos aguardando (long polling): a resposta chega na hora."""
    res = _api("getUpdates", offset=offset, timeout=espera, allowed_updates=["message", "callback_query"])
    meu_chat = str(env("TELEGRAM_CHAT_ID"))
    filtrados = []
    for u in res:
        origem = u.get("message") or (u.get("callback_query") or {}).get("message") or {}
        if str(origem.get("chat", {}).get("id")) == meu_chat:
            filtrados.append(u)
        else:
            log("Telegram: ignorando mensagem de chat não autorizado")
    proximo = res[-1]["update_id"] + 1 if res else offset
    return filtrados, proximo


def descobrir_chats() -> list[dict]:
    res = _api("getUpdates", timeout=0)
    chats = {}
    for u in res:
        msg = u.get("message") or {}
        c = msg.get("chat")
        if c:
            chats[c["id"]] = {"id": c["id"], "nome": c.get("first_name") or c.get("title"), "usuario": c.get("username")}
    return list(chats.values())
