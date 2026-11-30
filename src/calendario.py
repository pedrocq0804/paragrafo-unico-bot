"""Calendário de prazos: datas previsíveis que rendem post.

As regras ficam aqui; as datas fixas extras ficam em calendario.yaml, que
você pode editar livremente.
"""
from __future__ import annotations

from datetime import date, timedelta

import holidays
import yaml

from .util import RAIZ, config


def _feriados(ano: int):
    sub = (config().get("feriados") or {}).get("subdivisao")
    return holidays.Brazil(years=[ano, ano + 1], subdiv=sub) if sub else holidays.Brazil(years=[ano, ano + 1])


def eh_dia_util_salario(d: date) -> bool:
    """Para pagamento de salário, sábado conta como dia útil; domingo e feriado não."""
    return d.weekday() != 6 and d not in _feriados(d.year)


def quinto_dia_util(ano: int, mes: int) -> date:
    d, contagem = date(ano, mes, 1), 0
    while True:
        if eh_dia_util_salario(d):
            contagem += 1
            if contagem == 5:
                return d
        d += timedelta(days=1)


def ultimo_dia_util_antes(d: date) -> date:
    """Se o prazo cai em domingo ou feriado, o pagamento deve ser antecipado."""
    while not eh_dia_util_salario(d):
        d -= timedelta(days=1)
    return d


DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def _nota_prazo(d: date) -> str:
    if eh_dia_util_salario(d):
        return f"Neste ano, o prazo é {d:%d/%m/%Y} ({DIAS[d.weekday()]})."
    return (f"Neste ano, {d:%d/%m} cai num(a) {DIAS[d.weekday()]}, então o pagamento deve ser antecipado "
            "para o dia útil anterior. [VERIFICAR a data exata antes de publicar]")


def black_friday(ano: int) -> date:
    # Sexta-feira seguinte à 4ª quinta-feira de novembro
    d = date(ano, 11, 1)
    quintas = 0
    while True:
        if d.weekday() == 3:
            quintas += 1
            if quintas == 4:
                return d + timedelta(days=1)
        d += timedelta(days=1)


def eventos_do_dia(hoje: date) -> list[dict]:
    eventos: list[dict] = []

    if hoje == quinto_dia_util(hoje.year, hoje.month):
        eventos.append({
            "tema": "Hoje é o 5º dia útil: prazo para a empresa pagar o salário do mês anterior",
            "fatos": [
                f"O 5º dia útil de {hoje:%m/%Y} é {hoje:%d/%m/%Y}.",
                "CLT, art. 459, § 1º: o salário mensal deve ser pago até o 5º dia útil do mês seguinte.",
                "Na contagem para pagamento de salário, o sábado conta como dia útil; domingos e feriados, não (entendimento do Ministério do Trabalho).",
            ],
        })

    p1 = ultimo_dia_util_antes(date(hoje.year, 11, 30))
    if hoje == p1:
        eventos.append({
            "tema": "Prazo da 1ª parcela do 13º salário",
            "fatos": [
                "Lei 4.749/1965, art. 2º: a 1ª parcela (adiantamento) é paga entre fevereiro e novembro, de uma só vez, e corresponde à metade do salário do mês anterior.",
                "A 1ª parcela não tem desconto de INSS nem de IR; os descontos ficam para a 2ª.",
                _nota_prazo(date(hoje.year, 11, 30)),
            ],
        })

    p2 = ultimo_dia_util_antes(date(hoje.year, 12, 20))
    if hoje == p2:
        eventos.append({
            "tema": "Prazo da 2ª parcela do 13º salário",
            "fatos": [
                "Lei 4.749/1965, art. 1º: a 2ª parcela do 13º deve ser paga até 20 de dezembro.",
                "Na 2ª parcela incidem os descontos de INSS e IR sobre o valor total do 13º.",
                _nota_prazo(date(hoje.year, 12, 20)),
            ],
        })

    if hoje == black_friday(hoje.year) - timedelta(days=1):
        eventos.append({
            "tema": "Véspera da Black Friday: direitos do consumidor nas compras",
            "fatos": [
                "CDC, art. 49: em compra fora do estabelecimento (internet, telefone), há 7 dias de arrependimento.",
                "CDC, art. 30 e 35: a oferta anunciada vincula o fornecedor.",
            ],
        })

    # Datas fixas editáveis
    arquivo = RAIZ / "calendario.yaml"
    if arquivo.exists():
        with open(arquivo, encoding="utf-8") as f:
            extras = yaml.safe_load(f) or []
        for item in extras:
            dia, mes = (int(x) for x in str(item["data"]).split("/"))
            if (hoje.day, hoje.month) == (dia, mes):
                eventos.append({"tema": item["tema"], "fatos": item.get("fatos", [])})

    for e in eventos:
        e["quadro"] = "PRAZO"
    return eventos
