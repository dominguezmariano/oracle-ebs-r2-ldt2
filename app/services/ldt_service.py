import hashlib

from app.models.ambiente import Ambiente


TIPOS_OBJETO = {
    "LOOKUPS":            "Lookup Types",
    "CONCPROG":           "Concurrent Programs",
    "RESPONSIBILITIES":   "Responsibilities",
    "ALERTS":             "Alerts",
    "VALUESETS":          "Value Sets",
    "MENU":               "Menus",
    "DESCFLEXS":          "Descriptive Flexfields",
    "FNDMSGS":            "FND Messages",
    "FORMPERS":           "Form Personalizations",
    "MENU_ENTRY":         "Menu Entries",
    "DESCFLEXS_CTXT_ATT": "DFF Context Attributes",
    "DESCFLEXS_CTXT":     "DFF Contexts",
    "PROFILES":           "Profile Options",
    "REQUESTGRP":         "Request Groups",
    "REQUESTGRPU":        "Request Group Units",
    "FUNCTIONS":          "Form Functions",
    "FORMS":              "Forms",
    "KEYFLEXS":           "Key Flexfields",
    "XDOTMLP":            "XDO Data Sources",
    "REQSETLNK":          "Request Sets",
}

ADDITIONAL_HINTS = {
    "FORMPERS":           ["Secuencia", "Nombre del Form", "", ""],
    "MENU_ENTRY":         ["Menú padre", "Function Name", "Sub-menu", "Entry Sequence"],
    "PROFILES":           ["Nivel (RESPONSIBILITY/APPLICATION)", "Valor del nivel",
                           "Mostrar valores (Y/N)", "Valor del profile"],
    "REQUESTGRPU":        ["Tipo de unidad (P/S/A)", "Nombre programa/set", "", ""],
    "DESCFLEXS_CTXT":     ["Context Code", "", "", ""],
    "XDOTMLP":            ["App del Template (opcional)", "Template Code (opcional)", "", ""],
    "DESCFLEXS_CTXT_ATT": ["Context Code", "End User Column", "Application Column", "Column Seq Num"],
}

# Comodines disponibles en plantillas:
#   %OBJECT_NAME%     → item['OBJ_TYPE']       (clave usada en FNDLOAD)
#   %OBJ_NAME%        → item['OBJ_NAME']        (nombre legible)
#   %APPL_SHORT_NAME% → item['APP_SHORT_NAME']  (alias de %VIEW_APPSNAME%)
#   %VIEW_APPSNAME%   → item['APP_SHORT_NAME']  (nombre canónico LCT para LOOKUPS)
#   %OBJ_DESC%        → item['OBJ_DESC']
#   %ADDITIONAL_1..4% → item['ADDITIONAL_1'..'4']
#   %SEQUENCE_NUM% / %XX_SEQUENCE_NUM% → secuencia: ADDITIONAL_1 (FORMPERS) o
#                       ADDITIONAL_4 (MENU_ENTRY), ver item_sequence()
#   %FORM_NAME%       → item['ADDITIONAL_2']  (FORMPERS)
#   %CONTEXT_CODE%    → item['ADDITIONAL_1']  (DESCFLEXS_CTXT_ATT)
#   %END_USER_COLNAME%→ item['ADDITIONAL_2']  (DESCFLEXS_CTXT_ATT)
#   %TMPL_APP_SHORT_NAME% / %TEMPLATE_CODE% → ADDITIONAL_1 / ADDITIONAL_2  (XDOTMLP)
#   %APPL_COL_NAME%   → item['ADDITIONAL_3']  (DESCFLEXS_CTXT_ATT)
#   %PROFILE_KEY%     → hash corto de ADDITIONAL_1..4 (nombres de archivo únicos por filtros)
#   %LEV% / %LEV_NAME% / %PROFILE_VALUES% → ADDITIONAL_1 / 2 / 3 (PROFILES)
#   %APPL_ID%         → item['APP_ID'] (id de la aplicación; lo completa el route)
#   %FUNCTION_NAME%   → item['ADDITIONAL_2']  (MENU_ENTRY)
#   %SUB_MENU_NAME%   → item['ADDITIONAL_3']  (MENU_ENTRY)
#   $dbUser/$dbPass   → literal (se reemplaza en segunda etapa)
#   %DB_USER%         → usuario DB
#   %DB_PASS%         → contraseña DB
#   %DB_DSN%          → host:port/service


def profile_key(item: dict) -> str:
    """Identificador corto y estable (6 hex) de los filtros del item (ADDITIONAL_1..4),
    para que dos selecciones del mismo objeto con filtros distintos no pisen el archivo.
    Mismos filtros => mismo valor. Vacio si no hay ningun filtro."""
    parts = [str(item.get(f"ADDITIONAL_{i}") or "") for i in range(1, 5)]
    if not any(parts):
        return ""
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:6]


def item_sequence(item: dict) -> str:
    """Secuencia del objeto: en MENU_ENTRY va en ADDITIONAL_4 (Entry Sequence); en
    FORMPERS (y el resto) en ADDITIONAL_1."""
    key = ("ADDITIONAL_4" if (item.get("OBJ_CODE") or "").upper()
           in ("MENU_ENTRY", "DESCFLEXS_CTXT_ATT") else "ADDITIONAL_1")
    return str(item.get(key) or "")


def _reemplazar(texto: str, item: dict, ambiente: Ambiente,
                db_user: str, db_pass: str) -> str:
    if not texto:
        return ""
    dsn = f"{ambiente.host}:{ambiente.puerto}/{ambiente.service_name}"
    app_short = item.get("APP_SHORT_NAME") or ""
    replacements = {
        "%DB_USER%":         db_user,
        "%DB_PASS%":         db_pass,
        "%DB_DSN%":          dsn,
        "%OBJECT_NAME%":     item.get("OBJ_TYPE") or "",
        "%OBJ_NAME%":        item.get("OBJ_NAME") or "",
        "%APPL_SHORT_NAME%": app_short,
        "%VIEW_APPSNAME%":   app_short,
        "%OBJ_DESC%":        item.get("OBJ_DESC") or "",
        # Según el tipo (ver ADDITIONAL_HINTS): FORMPERS usa secuencia=ADDITIONAL_1 y
        # form=ADDITIONAL_2; MENU_ENTRY usa function=ADDITIONAL_2, sub-menú=ADDITIONAL_3
        # y secuencia=ADDITIONAL_4.
        "%SEQUENCE_NUM%":    item_sequence(item),
        "%XX_SEQUENCE_NUM%": item_sequence(item),
        "%FORM_NAME%":       item.get("ADDITIONAL_2") or "",
        "%FUNCTION_NAME%":   item.get("ADDITIONAL_2") or "",
        "%SUB_MENU_NAME%":   item.get("ADDITIONAL_3") or "",
        # DESCFLEXS_CTXT_ATT: contexto=ADD1, end user column=ADD2, application column=ADD3,
        # secuencia (Column Seq Num)=ADD4
        "%CONTEXT_CODE%":    item.get("ADDITIONAL_1") or "",
        "%END_USER_COLNAME%": item.get("ADDITIONAL_2") or "",
        "%APPL_COL_NAME%":   item.get("ADDITIONAL_3") or "",
        "%APPL_ID%":         item.get("APP_ID") or "",
        # PROFILES: nivel=ADD1, valor del nivel=ADD2, mostrar valores=ADD3
        "%PROFILE_KEY%":     profile_key(item),
        "%FILTER_KEY%":      profile_key(item),
        # REQUESTGRPU: tipo de unidad=ADD1, nombre de programa/set=ADD2
        # XDOTMLP: app del template=ADD1, template code=ADD2
        "%TMPL_APP_SHORT_NAME%": item.get("ADDITIONAL_1") or "",
        "%TEMPLATE_CODE%":   item.get("ADDITIONAL_2") or "",
        "%UNIT_TYPE%":       item.get("ADDITIONAL_1") or "",
        "%UNIT_NAME%":       item.get("ADDITIONAL_2") or "",
        "%LEV%":             item.get("ADDITIONAL_1") or "",
        "%LEV_NAME%":        item.get("ADDITIONAL_2") or "",
        "%PROFILE_VALUES%":  item.get("ADDITIONAL_3") or "",
        "%ADDITIONAL_1%":    item.get("ADDITIONAL_1") or "",
        "%ADDITIONAL_2%":    item.get("ADDITIONAL_2") or "",
        "%ADDITIONAL_3%":    item.get("ADDITIONAL_3") or "",
        "%ADDITIONAL_4%":    item.get("ADDITIONAL_4") or "",
    }
    for token, valor in replacements.items():
        # Oracle puede devolver numéricos (ej. la secuencia en ADDITIONAL_1)
        texto = texto.replace(token, str(valor))
    return texto


class LdtService:

    @staticmethod
    def tipos_disponibles() -> dict:
        return TIPOS_OBJETO

    @staticmethod
    def additional_hints(type_code: str) -> list:
        return ADDITIONAL_HINTS.get(type_code, ["", "", "", ""])

    @staticmethod
    def generar_desde_item(item: dict, ambiente: Ambiente,
                           db_user: str, db_pass: str) -> str:
        """
        Genera las sentencias FNDLOAD para un item usando las PlantillaLdt
        configuradas en la BD para su tipo de objeto.
        Devuelve un string con una o más líneas (según las secuencias habilitadas).
        """
        from app.models.plantilla_ldt import PlantillaLdt

        type_code = item.get("OBJ_CODE", "")
        plantillas = (
            PlantillaLdt.query
            .filter_by(codigo_tipo=type_code, habilitado=True)
            .order_by(PlantillaLdt.secuencia)
            .all()
        )

        if not plantillas:
            raise ValueError(
                f"No hay plantillas habilitadas para el tipo '{type_code}'. "
                f"Configurálas en Configuración › Plantillas FNDLOAD."
            )

        lineas = []
        for pl in plantillas:
            partes = [pl.ejecutable]
            for param in pl.parametros():
                partes.append(_reemplazar(param, item, ambiente, db_user, db_pass))
            lineas.append(" ".join(partes))

        return "\n".join(lineas)
