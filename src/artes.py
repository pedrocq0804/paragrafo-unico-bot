"""Gera as imagens do carrossel (PNG 1080x1350) e do story (PNG 1080x1920) a partir do JSON do post."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markupsafe import escape
from playwright.sync_api import sync_playwright

from .util import RAIZ, config, env, log

ROTULOS = {
    "PRAZO": "Prazo",
    "POLEMICA": "Polêmica da semana",
    "SEU_DIREITO": "Seu direito",
    "FUNDAMENTAIS": "Direitos fundamentais",
}


def _grifar(texto: str, destaque: str | None) -> str:
    seguro = str(escape(texto or ""))
    if destaque:
        d = str(escape(destaque))
        if d in seguro:
            return seguro.replace(d, f'<span class="hl">{d}</span>', 1)
    return seguro


def _nome_marca() -> str:
    nome = config()["perfil"]["nome"]
    partes = nome.rsplit(" ", 1)
    if len(partes) == 2:
        return f'{escape(partes[0])} <span class="hl">{escape(partes[1])}</span>'
    return str(escape(nome))


def _abrir_navegador(p):
    try:
        return p.chromium.launch(executable_path=env("CHROME_PATH"))
    except Exception:  # noqa: BLE001  navegador ainda não instalado nesta máquina
        log("Artes: instalando o Chromium (só na primeira vez)…")
        subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=True)
        return p.chromium.launch()


def gerar_story(capa: Path, pasta: Path) -> Path:
    """Story vertical que divulga o post novo, usando a capa do carrossel."""
    cfg = config()["perfil"]
    jenv = Environment(loader=FileSystemLoader(RAIZ / "templates"), autoescape=True)
    html = jenv.get_template("story.html").render(
        capa=capa.resolve().as_uri(), arroba=cfg["arroba"], nome_marca=_nome_marca(),
        fonts=(RAIZ / "assets" / "fonts").as_uri(),
    )
    html_path = pasta / "_story.html"
    html_path.write_text(html, encoding="utf-8")
    destino = pasta / "story.png"
    with sync_playwright() as p:
        navegador = _abrir_navegador(p)
        pagina = navegador.new_page(viewport={"width": 1080, "height": 1920})
        pagina.goto(html_path.as_uri())
        pagina.wait_for_function("document.title === 'pronto'", timeout=15000)
        pagina.screenshot(path=str(destino), clip={"x": 0, "y": 0, "width": 1080, "height": 1920})
        navegador.close()
    html_path.unlink()
    log(f"Artes: story em {destino}")
    return destino


def gerar_imagens(post: dict, pasta: Path) -> list[Path]:
    pasta.mkdir(parents=True, exist_ok=True)
    cfg = config()["perfil"]
    jenv = Environment(loader=FileSystemLoader(RAIZ / "templates"), autoescape=True)
    tpl = jenv.get_template("slide.html")
    fonts = (RAIZ / "assets" / "fonts").as_uri()
    slides = post["slides"]
    arquivos: list[Path] = []
    with sync_playwright() as p:
        navegador = _abrir_navegador(p)
        pagina = navegador.new_page(viewport={"width": 1080, "height": 1350})
        for i, s in enumerate(slides, start=1):
            s = dict(s)
            if s["tipo"] == "capa":
                s["titulo_html"] = _grifar(s.get("titulo", ""), s.get("destaque"))
            if s["tipo"] == "final":
                s["titulo_html"] = _grifar(s.get("titulo", ""), None)
            html = tpl.render(
                slide=s, indice=i, total=len(slides), quadro=post["quadro"],
                rotulo=ROTULOS.get(post["quadro"], "Seu direito"), arroba=cfg["arroba"],
                aviso=cfg["aviso_legal"], nome_marca=_nome_marca(), fonts=fonts,
            )
            html_path = pasta / f"_slide{i}.html"
            html_path.write_text(html, encoding="utf-8")
            pagina.goto(html_path.as_uri())
            pagina.wait_for_function("document.title === 'pronto'", timeout=15000)
            destino = pasta / f"slide{i:02d}.png"
            pagina.screenshot(path=str(destino), clip={"x": 0, "y": 0, "width": 1080, "height": 1350})
            html_path.unlink()
            arquivos.append(destino)
        navegador.close()
    log(f"Artes: {len(arquivos)} imagens em {pasta}")
    return arquivos
