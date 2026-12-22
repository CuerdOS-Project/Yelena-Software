import core.settings as app_settings

KEYS = ("nav_position", "nav_labels", "nav_align", "cat_nav_mode", "cat_bar_icons",
        "nav_menu", "nav_style")
BOOL_KEYS = ("nav_labels", "nav_menu")

PRESET_ORDER = ("classic", "compact", "sidebar", "discover", "gnome", "cosmic", "ubuntu", "yelena")

PRESETS = {
    "classic": {"nav_position": "top", "nav_labels": True, "nav_align": "center",
                "cat_nav_mode": "home", "cat_bar_icons": "off", "nav_menu": False,
                "nav_style": ""},
    "compact": {"nav_position": "top", "nav_labels": False, "nav_align": "left",
                "cat_nav_mode": "nav", "cat_bar_icons": "off", "nav_menu": False,
                "nav_style": ""},
    "sidebar": {"nav_position": "left", "nav_labels": True, "nav_align": "center",
                "cat_nav_mode": "nav", "cat_bar_icons": "off", "nav_menu": False,
                "nav_style": ""},
    # Estilos que imitan tiendas de aplicaciones conocidas.
    # KDE Discover: barra lateral con buscador arriba, Ajustes/Acerca de
    # junto a las páginas y las categorías debajo.
    "discover": {"nav_position": "left", "nav_labels": True, "nav_align": "center",
                 "cat_nav_mode": "nav", "cat_bar_icons": "off", "nav_menu": False,
                 "nav_style": "discover"},
    # GNOME Software: lupa a la izquierda, pestañas centradas, menú a la
    # derecha y categorías como tarjetas en Explorar.
    "gnome": {"nav_position": "top", "nav_labels": True, "nav_align": "center",
              "cat_nav_mode": "home", "cat_bar_icons": "off", "nav_menu": False,
              "nav_style": "gnome"},
    # COSMIC Store: menú arriba de la barra lateral, buscador fijo arriba y
    # categorías entre Explorar e Instaladas.
    "cosmic": {"nav_position": "left", "nav_labels": True, "nav_align": "center",
               "cat_nav_mode": "nav", "cat_bar_icons": "off", "nav_menu": False,
               "nav_style": "cosmic"},
    # Ubuntu Software Center (App Center): título arriba, Explorar y categorías,
    # y Gestionar/Acerca de fijos abajo; buscador fijo arriba del contenido.
    "ubuntu": {"nav_position": "left", "nav_labels": True, "nav_align": "center",
               "cat_nav_mode": "nav", "cat_bar_icons": "off", "nav_menu": False,
               "nav_style": "ubuntu"},
    # Yelena: barra general arriba (con botón Volver a la izquierda) y las
    # categorías como una columna de iconos a la izquierda del inicio.
    "yelena": {"nav_position": "top", "nav_labels": True, "nav_align": "center",
               "cat_nav_mode": "side", "cat_bar_icons": "off", "nav_menu": False,
               "nav_style": "yelena"},
}


def back_in_header() -> bool:
    """El botón Volver vive en la barra superior en todas las disposiciones,
    así que las páginas no dibujan el suyo."""
    return True


def current() -> dict:
    cur = {k: app_settings.get_bool(k) if k in BOOL_KEYS else app_settings.get(k)
           for k in KEYS}
    if cur["nav_style"] == "phosh":
        cur.update(PRESETS["classic"])
    if cur["nav_align"] == "right":
        cur["nav_align"] = "left"
    return cur


def detect() -> str:
    cur = current()
    for name, values in PRESETS.items():
        if all(cur[k] == v for k, v in values.items()):
            return name
    return "custom"


def normalize(prev: dict, new: dict) -> dict:
    new = dict(new)
    # Un estilo de tienda solo vale con su disposición exacta: si se toca
    # cualquier otro ajuste, pasa a "personalizada".
    if new["nav_style"] == prev["nav_style"] and any(
            new[k] != prev[k] for k in KEYS if k != "nav_style"):
        new["nav_style"] = ""
    if new["nav_menu"] == prev["nav_menu"] and any(
            new[k] != prev[k] for k in KEYS if k != "nav_menu"):
        new["nav_menu"] = False
    horizontal = new["nav_position"] in ("top", "bottom")
    if horizontal and new["cat_nav_mode"] == "nav" and new["nav_align"] == "center":
        if new["cat_nav_mode"] != prev["cat_nav_mode"] and new["nav_align"] == prev["nav_align"]:
            new["nav_align"] = "left"
        else:
            new["cat_nav_mode"] = "home"
    return new


def apply(values: dict) -> dict:
    prev = current()
    new = normalize(prev, {**prev, **values})
    for key in KEYS:
        if key in BOOL_KEYS:
            app_settings.set_bool(key, new[key])
        else:
            app_settings.set_value(key, new[key])
    app_settings.save()
    return new
