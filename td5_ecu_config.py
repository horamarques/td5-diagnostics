"""Documented ECU settings available as local drafts."""

import re

YES_NO = {"yes": "Sim", "no": "Não"}
ON_OFF = {"on": "Ativado", "off": "Desativado"}


def field(key, label, kind="select", options=None):
    return {"key": key, "label": label, "kind": kind, "options": options or {}}


MODULES = (
    {
        "id": "engine", "label": "Motor · Lucas Td5",
        "fields": [
            *(field(f"injector_{n}", f"Código do injetor {n}", "injector") for n in range(1, 6)),
            field("throttle_tracks", "Pistas do acelerador", options={"2": "Duas", "3": "Três"}),
        ],
        "reads": ["Referência e versão", "Variante", "VIN no histórico de programação (NNN)",
                  "Data e número de montagem no histórico (NNN)"],
        "service": ["Ler e exportar falhas", "Apagar falhas", "Testar saídas",
                    "Reaprender sincronização com a BCU", "Programar mapa em ECU compatível"],
    },
    {
        "id": "slabs", "label": "Suspensão e ABS · WABCO SLABS",
        "fields": [
            field("height_left", "Altura-alvo esquerda (contagens)", "height"),
            field("height_right", "Altura-alvo direita (contagens)", "height"),
            field("calibrated", "Estado de calibração", options=YES_NO),
            field("transport", "Modo de transporte", options=ON_OFF),
            field("suspension", "Tipo de suspensão", options={"air": "Pneumática", "coil": "Molas"}),
            field("tested", "Estado de validação do módulo", options=YES_NO),
        ],
        "reads": ["Alturas atuais esquerda e direita", "Configuração e estado",
                  "Alturas-alvo guardadas · indisponíveis no diagnóstico documentado"],
        "service": ["Ler e exportar falhas e ocorrências", "Apagar falhas", "Testar saídas",
                    "Calibrar alturas", "Purga ABS"],
    },
    {
        "id": "bcu", "label": "Carroçaria · Valeo BCU",
        "fields": [
            *(field(key, label, options=ON_OFF) for key, label in (
                ("speed_lock", "Fecho em andamento"), ("single_entry", "Abertura seletiva"),
                ("mislock", "Aviso de fecho falhado"), ("key_warning", "Aviso de chave na ignição"),
                ("remote_battery", "Aviso de pilha fraca"), ("bulb_failure", "Deteção de lâmpada de pisca avariada"),
            )),
            field("superlock", "Supertrancamento", options={
                "disabled": "Desativado", "remote": "Só comando",
                "single": "Comando ou chave uma vez", "double": "Comando ou chave duas vezes",
            }),
            field("vin", "VIN · escrita depende do estado da BCU", "vin"),
        ],
        "reads": ["VIN", "Número de série", "Data da BCU", "Referência de hardware",
                  "Referência de software", "Versão do alarme"],
        "service": ["Programar comandos"],
    },
    {
        "id": "cluster", "label": "Quadrante · configuração através da BCU",
        "fields": [
            field("gearbox", "Caixa", options={"manual": "Manual", "automatic": "Automática"}),
            field("engine", "Motor", options={"diesel": "Diesel", "petrol": "Gasolina"}),
            *(field(key, f"Indicação {key.upper()}", options=ON_OFF) for key in ("ace", "sls", "hdc")),
        ],
        "reads": ["Configuração do quadrante"],
        "service": [],
    },
    {
        "id": "srs", "label": "Airbags · TRW SPS Tipo 2A",
        "fields": [field("vin", "VIN do módulo de substituição", "vin")],
        "reads": ["VIN e configuração do módulo"],
        "service": ["Ler e exportar falhas", "Apagar falhas"],
    },
    {
        "id": "gearbox", "label": "Caixa automática · Bosch GS8.87.0", "fields": [],
        "reads": ["Configuração da caixa"],
        "service": ["Ler e exportar falhas", "Apagar falhas", "Repor valores adaptativos"],
    },
    {
        "id": "ace", "label": "Controlo de inclinação · Lucas ACE", "fields": [],
        "reads": ["Configuração ACE"],
        "service": ["Ler e exportar falhas", "Apagar falhas", "Testar saídas", "Purga ACE"],
    },
)


def validate_draft(module_id, proposed):
    module = next((module for module in MODULES if module["id"] == module_id), None)
    if module is None or not isinstance(proposed, dict):
        raise ValueError("Módulo ou rascunho inválido.")
    fields = {entry["key"]: entry for entry in module["fields"]}
    if not proposed.keys() <= fields.keys():
        raise ValueError("O rascunho contém um parâmetro desconhecido.")
    draft = {}
    for key, value in proposed.items():
        entry = fields[key]
        if not isinstance(value, str):
            raise ValueError(f"Valor inválido · {entry['label']}")
        value = value.strip()
        if not value:
            continue
        kind = entry["kind"]
        if kind in ("vin", "injector"):
            value = value.upper()
        valid = (
            value in entry["options"] if kind == "select"
            else bool(re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", value)) if kind == "vin"
            else bool(re.fullmatch(r"[A-Z0-9]{5}", value)) if kind == "injector"
            else bool(re.fullmatch(r"[0-9]{1,3}", value)) and int(value) <= 255
        )
        if not valid:
            raise ValueError(f"Valor inválido · {entry['label']}")
        draft[key] = value
    return draft
