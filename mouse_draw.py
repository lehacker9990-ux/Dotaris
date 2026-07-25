"""
mouse_draw.py
Pilote la souris pour reproduire une liste de tracés (paths).

Correction clé par rapport à la version initiale :
- On ne fait plus un clic isolé à chaque point (ce qui ne trace rien
  de continu), mais on MAINTIENT le bouton gauche enfoncé pendant tout
  un tracé (mouseDown -> déplacements -> mouseUp), comme le ferait une
  main humaine avec un pinceau.
"""

import ctypes
import sys
import pyautogui
import time

# --- Raccourci clavier global pour arrêter le dessin ---
# On utilise le module "keyboard" car, contrairement à un raccourci
# tkinter classique, il fonctionne même si la fenêtre de l'app n'a
# pas le focus (ce qui est le cas pendant le dessin, puisque c'est
# Paint/le logiciel cible qui a le focus). Le module est optionnel :
# si non installé, on continue de fonctionner (juste sans raccourci).
try:
    import keyboard
    _KEYBOARD_AVAILABLE = True
except ImportError:
    _KEYBOARD_AVAILABLE = False

# --- Correction DPI (Windows) ---
# Sans ça, si l'affichage Windows est en 125%/150%/200%, les
# coordonnées que pyautogui calcule ne correspondent PAS aux pixels
# physiques réels : le dessin apparaît minuscule et mal placé
# (symptôme typique : seul un petit fragment du tracé est visible).
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # fallback ancien Windows
        except Exception:
            pass

# Sécurité intégrée à pyautogui : bouger la souris dans un coin de
# l'écran (0,0) interrompt immédiatement le script.
pyautogui.FAILSAFE = True

# Réduit le délai par défaut entre deux appels pyautogui (plus rapide).
pyautogui.PAUSE = 0.01


# --------------------------------------------------------------------- #
# Pilotage souris "bas niveau" via SendInput (Windows uniquement)
# --------------------------------------------------------------------- #
# Pourquoi ne pas se contenter de pyautogui.moveTo/mouseDown/mouseUp ici :
# en interne, pyautogui déplace le curseur avec SetCursorPos() (une
# simple téléportation de la position, sans passer par le pipeline
# d'entrée standard) puis clique avec l'ancienne fonction mouse_event()
# — que Microsoft considère lui-même comme dépréciée au profit de
# SendInput(). Beaucoup de logiciels (dont certaines versions de
# Paint, les applications du Store Windows, les jeux...) écoutent le
# flux d'entrée "unifié" produit par SendInput() et ne réagissent tout
# simplement PAS aux événements générés par SetCursorPos()/mouse_event().
#
# C'est exactement le symptôme observé : le clic ne "prend" que si un
# vrai mouvement matériel de la souris a eu lieu entre-temps — lequel,
# lui, passe bien par SendInput() via le pilote de la souris.
#
# On réimplémente donc ici le déplacement ET le clic avec SendInput(),
# en combinant systématiquement position ET action dans la même trame
# d'entrée, comme le recommande Microsoft pour ce cas précis (piloter
# un dessin dans un logiciel de dessin par automatisation).
_USE_SENDINPUT = False

if sys.platform == "win32":
    try:
        PUL = ctypes.POINTER(ctypes.c_ulong)

        class _MouseInput(ctypes.Structure):
            _fields_ = [
                ("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", PUL),
            ]

        class _InputUnion(ctypes.Union):
            _fields_ = [("mi", _MouseInput)]

        class _Input(ctypes.Structure):
            _fields_ = [("type", ctypes.c_ulong), ("union", _InputUnion)]

        _INPUT_MOUSE = 0
        _MOUSEEVENTF_MOVE = 0x0001
        _MOUSEEVENTF_LEFTDOWN = 0x0002
        _MOUSEEVENTF_LEFTUP = 0x0004
        _MOUSEEVENTF_ABSOLUTE = 0x8000
        _MOUSEEVENTF_VIRTUALDESK = 0x4000  # nécessaire pour un rendu
        # correct des coordonnées absolues en multi-écrans (sinon
        # SendInput ne mappe les coordonnées que sur l'écran principal)

        _SM_XVIRTUALSCREEN = 76
        _SM_YVIRTUALSCREEN = 77
        _SM_CXVIRTUALSCREEN = 78
        _SM_CYVIRTUALSCREEN = 79

        def _virtual_screen_rect():
            gsm = ctypes.windll.user32.GetSystemMetrics
            return (
                gsm(_SM_XVIRTUALSCREEN), gsm(_SM_YVIRTUALSCREEN),
                gsm(_SM_CXVIRTUALSCREEN), gsm(_SM_CYVIRTUALSCREEN),
            )

        def _to_absolute(x, y):
            """
            Convertit des coordonnées écran (pixels physiques, comme
            celles utilisées partout ailleurs dans ce fichier) vers
            le repère normalisé 0-65535 attendu par SendInput en mode
            MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, calé sur
            l'ensemble du bureau virtuel (tous écrans confondus).
            """
            vleft, vtop, vwidth, vheight = _virtual_screen_rect()
            vwidth = max(vwidth, 1)
            vheight = max(vheight, 1)
            ax = int(round((x - vleft) * 65535 / vwidth))
            ay = int(round((y - vtop) * 65535 / vheight))
            return ax, ay

        def _send_mouse_event(x, y, flags):
            ax, ay = _to_absolute(x, y)
            extra = ctypes.c_ulong(0)
            ii = _InputUnion()
            ii.mi = _MouseInput(ax, ay, 0, flags, 0, ctypes.pointer(extra))
            inp = _Input(_INPUT_MOUSE, ii)
            ctypes.windll.user32.SendInput(1, ctypes.pointer(inp), ctypes.sizeof(inp))

        def _win_move_to(x, y):
            _send_mouse_event(
                x, y,
                _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK)

        def _win_mouse_down(x, y):
            _send_mouse_event(
                x, y,
                _MOUSEEVENTF_LEFTDOWN | _MOUSEEVENTF_MOVE
                | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK)

        def _win_mouse_up(x, y):
            _send_mouse_event(
                x, y,
                _MOUSEEVENTF_LEFTUP | _MOUSEEVENTF_MOVE
                | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK)

        _USE_SENDINPUT = True
    except Exception:
        # En cas de problème (permissions, plateforme inattendue...),
        # on retombe simplement sur pyautogui plus bas.
        _USE_SENDINPUT = False


def _move_to(x, y, duration=0.0):
    """Déplace le curseur vers (x, y) — via SendInput sous Windows
    (fiable avec les logiciels de dessin), via pyautogui ailleurs."""
    if _USE_SENDINPUT:
        if duration and duration > 0:
            start_x, start_y = pyautogui.position()
            steps = max(1, int(duration / 0.01))
            for i in range(1, steps + 1):
                ix = start_x + (x - start_x) * i / steps
                iy = start_y + (y - start_y) * i / steps
                _win_move_to(ix, iy)
                time.sleep(duration / steps)
        else:
            _win_move_to(x, y)
    else:
        pyautogui.moveTo(x, y, duration=duration)


def _mouse_down(x, y):
    """Enfonce le bouton gauche à la position (x, y) — la position
    est renvoyée dans la même trame SendInput pour garantir que le
    clic soit bien reconnu à cet endroit précis par l'application
    cible (voir explication en haut du fichier)."""
    if _USE_SENDINPUT:
        _win_mouse_down(x, y)
    else:
        pyautogui.mouseDown()


def _mouse_up(x, y):
    """Relâche le bouton gauche à la position (x, y)."""
    if _USE_SENDINPUT:
        _win_mouse_up(x, y)
    else:
        pyautogui.mouseUp()


def check_screen_and_zone(start_x, start_y, paths, scale, log=print):
    """
    Vérifie AVANT de dessiner que toute la zone de dessin calculée
    tient bien dans l'écran réel, pour repérer un décalage/erreur
    d'échelle avant de lancer quoi que ce soit.
    """
    screen_w, screen_h = pyautogui.size()
    log(f"Résolution détectée par pyautogui : {screen_w}x{screen_h}")

    all_x = [x for path in paths for x, y in path]
    all_y = [y for path in paths for x, y in path]
    min_px = start_x + min(all_x) * scale
    max_px = start_x + max(all_x) * scale
    min_py = start_y + min(all_y) * scale
    max_py = start_y + max(all_y) * scale

    log(f"Zone de dessin calculée : X[{min_px:.0f} -> {max_px:.0f}] "
        f"Y[{min_py:.0f} -> {max_py:.0f}]")

    if max_px > screen_w or max_py > screen_h or min_px < 0 or min_py < 0:
        log("⚠️  ATTENTION : la zone calculée dépasse l'écran détecté. "
            "Le dessin risque d'être coupé ou mal placé. "
            "Vérifie l'échelle DPI de Windows (Paramètres > Affichage > "
            "Mise à l'échelle) ou réduis TARGET_WIDTH dans main.py.")


def densify_path(path, spacing=15):
    """
    Ajoute des points intermédiaires le long d'un tracé pour que le
    mode "points" (clics individuels) donne un contour continu au
    lieu de quelques points isolés très espacés.

    ATTENTION à la valeur de spacing : si elle est trop petite (ex:
    6px) par rapport à l'épaisseur du pinceau/crayon utilisé dans le
    logiciel cible, les points se chevauchent et le résultat a l'air
    d'un trait continu, exactement comme si on avait maintenu le clic
    enfoncé — ce qui peut donner l'impression que le mode "points" ne
    fonctionne pas. Pour un rendu où les points sont visiblement
    séparés (effet "pointillé"), utilise un spacing nettement plus
    grand que l'épaisseur de l'outil de dessin choisi dans Paint
    (typiquement 15-25px pour un pinceau de quelques pixels de large).

    Args:
        path (list[tuple[int,int]]): tracé simplifié (peu de points,
            un point par coin).
        spacing (int): distance approximative en pixels entre deux
            points consécutifs après densification. Plus petit =
            points plus rapprochés (rendu plus "plein", mais qui peut
            se confondre avec un trait continu). Plus grand = points
            plus espacés (rendu "pointillé" clairement visible, mais
            plus de trous dans le contour).

    Returns:
        list[tuple[int,int]]: tracé avec points intermédiaires ajoutés.
    """
    if len(path) < 2:
        return path

    dense = [path[0]]

    for (x1, y1), (x2, y2) in zip(path, path[1:]):
        dist = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        steps = max(1, int(dist / spacing))
        for s in range(1, steps + 1):
            t = s / steps
            dense.append((
                round(x1 + (x2 - x1) * t),
                round(y1 + (y2 - y1) * t)
            ))

    return dense


def get_mouse_position():
    """Renvoie la position actuelle de la souris (x, y). Utile pour
    une calibration pilotée depuis une interface graphique."""
    return pyautogui.position()


def estimate_draw_time(paths, scale=1.0, point_spacing=15,
                        move_duration=0.02, click_pause=0.02, countdown=3):
    """
    Estime la durée totale du dessin (en secondes), AVANT de lancer
    quoi que ce soit, à partir des mêmes paramètres que draw().

    L'estimation est approximative (elle ignore par exemple les temps
    de traitement internes de pyautogui.PAUSE), mais donne un ordre
    de grandeur fiable pour savoir si on lance un dessin de 10
    secondes ou de 10 minutes avant de s'engager.

    Args:
        paths: tracés à dessiner (en coordonnées "image", non
            mises à l'échelle).
        scale (float): échelle appliquée aux coordonnées (affecte le
            nombre de points générés par densify_path, puisque
            l'espacement est en pixels écran).
        point_spacing, move_duration, click_pause, countdown :
            identiques aux paramètres de draw().

    Returns:
        float: durée estimée en secondes (countdown inclus).
    """
    total = countdown

    for path in paths:
        if len(path) < 2:
            continue

        # point_spacing est fourni en unités "image" (comme dans
        # draw()) : la densification elle-même ne dépend pas de
        # scale, donc on l'applique directement.
        dense = densify_path(path, spacing=max(1, point_spacing))
        # par point : déplacement + petite pause + mouseDown/Up
        total += len(dense) * (move_duration + 0.02 + 2 * click_pause)

    return total


def draw(paths, start_x, start_y, scale=1.0, move_duration=0.02,
         countdown=3, click_pause=0.02, point_spacing=15, stop_event=None,
         log=print, stop_key="esc", pause_event=None, pause_key="space"):
    """
    Reproduit les tracés à l'écran en pilotant la souris, en mode
    "points" : un clic net (mouseDown + mouseUp) à chaque position
    d'un tracé densifié. C'est le seul mode disponible — plus fiable
    que le "trait continu" avec la plupart des logiciels de dessin
    (Paint compris), qui gèrent parfois mal le glisser-déposer simulé
    par pyautogui.

    Args:
        paths (list[list[tuple[int,int]]]): tracés issus de
            image_processing.image_to_lines().
        start_x, start_y (int): coordonnées écran du coin
            supérieur-gauche de la zone de dessin (origine des paths).
        scale (float): facteur d'échelle appliqué aux coordonnées.
        move_duration (float): durée du déplacement entre deux points
            (secondes). 0 = instantané.
        countdown (int): délai en secondes avant de commencer.
        click_pause (float): pause entre le mouseDown et le mouseUp
            de chaque clic (laisse le temps à l'appli de reconnaître
            le clic).
        point_spacing (int): espacement en pixels entre points après
            densification.
        stop_event (threading.Event): si fourni, permet d'interrompre
            proprement le dessin depuis un autre thread (ex : bouton
            "Arrêter" d'une interface graphique). Le dessin s'arrête
            au prochain point vérifié.
        log (callable): fonction utilisée pour afficher les messages
            (par défaut print). Une interface graphique peut passer
            sa propre fonction pour afficher les messages dans un
            widget au lieu de la console.
        stop_key (str | None): touche clavier qui interrompt le
            dessin à tout moment, même sans que la fenêtre de l'app
            ait le focus (nécessite le module "keyboard"). Mettre
            None pour désactiver. Par défaut "esc" (Échap).
        pause_event (threading.Event): si fourni, permet de mettre le
            dessin en pause (sans perdre la progression) depuis un
            autre thread ou via le raccourci pause_key. Le dessin
            reprend exactement là où il s'était arrêté dès que
            l'event est effacé (clear()).
        pause_key (str | None): touche clavier qui bascule pause/
            reprise à tout moment (nécessite le module "keyboard").
            Mettre None pour désactiver. Par défaut "espace".
    """

    check_screen_and_zone(start_x, start_y, paths, scale, log)

    if _USE_SENDINPUT:
        log("🖱️  Pilotage souris : SendInput natif Windows (compatible "
            "avec le plus de logiciels de dessin).")
    else:
        log("🖱️  Pilotage souris : pyautogui (SendInput indisponible sur "
            "cette plateforme). Si les clics ne sont pas reconnus par "
            "le logiciel cible, essaie de bouger légèrement la souris "
            "juste avant de lancer le dessin.")

    # --- Raccourcis clavier globaux (arrêt + pause) ---
    hotkey_registered = False
    pause_hotkey_registered = False

    def _toggle_pause():
        if pause_event is None:
            return
        if pause_event.is_set():
            pause_event.clear()
            log("▶️  Reprise du dessin.")
        else:
            pause_event.set()
            log("⏸️  Dessin en pause (appuie à nouveau sur "
                f"'{pause_key}' pour reprendre).")

    if stop_key and stop_event is not None:
        if _KEYBOARD_AVAILABLE:
            try:
                keyboard.add_hotkey(stop_key, stop_event.set)
                hotkey_registered = True
                log(f"⌨️  Raccourci d'arrêt actif : touche '{stop_key}' "
                    f"(fonctionne même sans cliquer sur la fenêtre).")
            except Exception as e:
                log(f"⚠️  Impossible d'activer le raccourci clavier "
                    f"'{stop_key}' : {e}")
        else:
            log("ℹ️  Module 'keyboard' non installé : les raccourcis "
                "clavier sont désactivés (utilise les boutons Arrêter/"
                "Pause). Installe-le avec : pip install keyboard")

    if pause_key and pause_event is not None and _KEYBOARD_AVAILABLE:
        try:
            keyboard.add_hotkey(pause_key, _toggle_pause)
            pause_hotkey_registered = True
            log(f"⌨️  Raccourci pause/reprise actif : touche "
                f"'{pause_key}'.")
        except Exception as e:
            log(f"⚠️  Impossible d'activer le raccourci pause "
                f"'{pause_key}' : {e}")

    log(f"Début dans {countdown} secondes... "
        f"(déplacez la souris dans un coin de l'écran, appuyez sur "
        f"'{stop_key}' pour arrêter ou '{pause_key}' pour "
        f"pause/reprise)")
    time.sleep(countdown)

    total = len(paths)
    stopped = False

    def _wait_while_paused():
        """Bloque tant que pause_event est actif, sans perdre la
        position en cours (le point courant sera rejoué après la
        reprise puisqu'on n'avance pas dans la boucle)."""
        if pause_event is None:
            return
        while pause_event.is_set():
            if stop_event is not None and stop_event.is_set():
                return
            time.sleep(0.1)

    try:
        for i, path in enumerate(paths):

            _wait_while_paused()

            if stop_event is not None and stop_event.is_set():
                stopped = True
                break

            if len(path) < 2:
                continue

            # Densification : sinon les points simplifiés (coins
            # seulement) laissent de gros trous entre les clics.
            dense_path = densify_path(path, spacing=point_spacing)

            # --- Un clic net à chaque position ---
            for x, y in dense_path:
                _wait_while_paused()
                if stop_event is not None and stop_event.is_set():
                    stopped = True
                    break
                px = start_x + x * scale
                py = start_y + y * scale

                _move_to(px, py, duration=move_duration)
                time.sleep(0.02)
                _mouse_down(px, py)
                time.sleep(click_pause)
                _mouse_up(px, py)
                time.sleep(click_pause)

            if stopped:
                break

            log(f"Tracé {i + 1}/{total} terminé ({len(path)} points)")

    except pyautogui.FailSafeException:
        log("⛔ Arrêt d'urgence : la souris a touché un coin de l'écran.")
        return
    except Exception as e:
        log(f"⛔ Erreur pendant le dessin : {e}")
        raise
    finally:
        # Toujours désenregistrer les raccourcis, sinon ils restent
        # actifs (voire dupliqués) au prochain lancement du dessin.
        if hotkey_registered:
            try:
                keyboard.remove_hotkey(stop_key)
            except Exception:
                pass
        if pause_hotkey_registered:
            try:
                keyboard.remove_hotkey(pause_key)
            except Exception:
                pass
        if pause_event is not None:
            pause_event.clear()

    if stopped:
        log("⏹️  Dessin interrompu par l'utilisateur.")
    else:
        log("✅ Dessin terminé.")


def calibrate_zone():
    """
    Calibration manuelle simple : demande à l'utilisateur de positionner
    la souris sur le coin supérieur-gauche de la zone de dessin, puis
    d'appuyer sur Entrée. Renvoie les coordonnées (x, y).

    À utiliser depuis main.py avant d'appeler draw().
    """
    input(
        "Positionnez la souris sur le coin SUPÉRIEUR-GAUCHE de la zone "
        "de dessin, puis appuyez sur Entrée..."
    )
    x, y = pyautogui.position()
    print(f"Position enregistrée : ({x}, {y})")
    return x, y


def calibrate_zone_two_points():
    """
    Calibration à deux points : coin supérieur-gauche PUIS coin
    inférieur-droit de la zone de dessin réelle (ex : les 4 coins de
    la feuille dans Paint).

    Contrairement à calibrate_zone() (un seul point), ça donne à la
    fois la POSITION et la TAILLE réelle de la zone disponible, donc
    l'échelle peut être calculée pour que le dessin remplisse au
    mieux la zone sans en sortir — plutôt que de se fier uniquement à
    une largeur cible en pixels choisie "à l'aveugle".

    Returns:
        tuple[int, int, int, int]: (x1, y1, x2, y2) avec (x1, y1) le
        coin supérieur-gauche et (x2, y2) le coin inférieur-droit.
    """
    input(
        "Positionnez la souris sur le coin SUPÉRIEUR-GAUCHE de la zone "
        "de dessin, puis appuyez sur Entrée..."
    )
    x1, y1 = pyautogui.position()
    print(f"Coin supérieur-gauche : ({x1}, {y1})")

    input(
        "Positionnez maintenant la souris sur le coin INFÉRIEUR-DROIT "
        "de la zone de dessin, puis appuyez sur Entrée..."
    )
    x2, y2 = pyautogui.position()
    print(f"Coin inférieur-droit : ({x2}, {y2})")

    x1, x2 = min(x1, x2), max(x1, x2)
    y1, y2 = min(y1, y2), max(y1, y2)

    return x1, y1, x2, y2


def scale_to_fit_zone(drawing_width, drawing_height, zone_width, zone_height):
    """
    Calcule l'échelle à appliquer pour que le dessin (drawing_width x
    drawing_height, en pixels "image") tienne entièrement dans la
    zone calibrée (zone_width x zone_height, en pixels écran), sans
    déformation (on garde le ratio largeur/hauteur d'origine).

    On prend le plus petit des deux ratios (largeur, hauteur) : c'est
    la dimension "la plus contraignante" qui détermine l'échelle
    finale, l'autre dimension aura simplement une marge.
    """
    if drawing_width <= 0 or drawing_height <= 0:
        return 1.0
    if zone_width <= 0 or zone_height <= 0:
        return 1.0

    scale_x = zone_width / drawing_width
    scale_y = zone_height / drawing_height
    return min(scale_x, scale_y)