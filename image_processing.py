"""
image_processing.py
Analyse une image et la transforme en une liste de tracés (paths)
exploitables par mouse_draw.py.

Chaque path est une liste de points (x, y) en pixels, dans le repère
de l'image (avant mise à l'échelle vers l'écran).
"""

import os
import cv2
import numpy as np


def _detect_watermark_bands(contours, img_w, img_h):
    """
    Détecte les bandes horizontales pleine largeur typiques des
    filigranes de banques d'images (bande noire en bas/haut avec le
    nom du site, "Image ID", etc.) et renvoie les plages en Y à
    exclure du dessin.
    """
    bands = []

    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        is_full_width_bar = w > 0.85 * img_w and h < 0.05 * img_h

        if not is_full_width_bar:
            continue

        # Bande proche du bord bas -> on exclut du bord de la bande
        # jusqu'au bas de l'image.
        if y > 0.7 * img_h:
            bands.append((y, img_h))
        # Bande proche du bord haut -> on exclut du haut de l'image
        # jusqu'au bord de la bande.
        elif y < 0.3 * img_h:
            bands.append((0, y + h))

    return bands


def _in_excluded_band(contour, bands):
    if not bands:
        return False
    x, y, w, h = cv2.boundingRect(contour)
    cy = y + h / 2
    return any(band_start <= cy <= band_end for band_start, band_end in bands)


def _dedupe_contours(contours, dist_ratio=0.15, area_ratio=0.4):
    """
    Élimine les contours quasi-identiques (même centre, taille proche)
    qui apparaissent typiquement en double sur un trait épais : Canny
    détecte les deux bords du même trait comme deux contours très
    proches et de taille très similaire. On garde le plus grand des
    deux et on jette l'autre.

    Les vrais détails internes distincts (œil, moustaches, etc.) ont
    des centres et des tailles très différents des contours voisins,
    donc ils ne sont jamais confondus avec des doublons.
    """
    infos = []
    for c in contours:
        area = cv2.contourArea(c)
        perimeter = cv2.arcLength(c, closed=True)
        x, y, w, h = cv2.boundingRect(c)
        cx, cy = x + w / 2, y + h / 2
        size = max(w, h, 1)
        infos.append({
            "contour": c, "area": area, "perimeter": perimeter,
            "cx": cx, "cy": cy, "size": size
        })

    # Plus grand contour en premier : on le garde préférentiellement
    infos.sort(key=lambda d: d["perimeter"], reverse=True)

    kept = []
    for info in infos:
        is_duplicate = False
        for k in kept:
            dist = ((info["cx"] - k["cx"]) ** 2 + (info["cy"] - k["cy"]) ** 2) ** 0.5
            max_size = max(info["size"], k["size"])
            same_position = dist < dist_ratio * max_size
            similar_area = (
                min(info["area"], k["area"]) >=
                area_ratio * max(info["area"], k["area"], 1)
            )
            if same_position and similar_area:
                is_duplicate = True
                break
        if not is_duplicate:
            kept.append(info)

    return [k["contour"] for k in kept]


def image_to_lines(image_path, max_dimension=600, epsilon_factor=0.0012,
                    min_perimeter=8):
    """
    Convertit une image en une liste de tracés (contours simplifiés).

    Args:
        image_path (str): chemin vers l'image à analyser.
        max_dimension (int): redimensionne l'image pour que sa plus
            grande dimension ne dépasse pas cette valeur. Réduit le
            nombre de points et accélère le dessin.
        epsilon_factor (float): facteur de simplification des contours
            (approxPolyDP). Plus il est grand, moins il y a de points,
            mais plus le tracé est approximatif.
        min_perimeter (float): ignore les contours dont le périmètre
            (en pixels, après redimensionnement) est inférieur à ce
            seuil. Filtre le bruit et les petits détails parasites
            (texte de filigrane, artefacts JPEG, etc.) qui, sinon,
            sont dessinés comme de petits gribouillis inutiles.

    Returns:
        list[list[tuple[int, int]]]: liste de tracés, chaque tracé
        étant une liste de points (x, y).
    """

    # --- Lecture de l'image ---
    # cv2.imread() échoue silencieusement sur Windows si le chemin
    # contient des caractères accentués/non-ASCII (ex: "téléchargé.png").
    # On lit le fichier en binaire nous-mêmes puis on le décode, ce qui
    # contourne ce problème d'encodage.
    if not os.path.isfile(image_path):
        raise Exception(
            f"Fichier introuvable : '{image_path}'. "
            f"Vérifie le nom exact et que le fichier est bien dans le "
            f"même dossier que ce script (ou utilise un chemin complet)."
        )

    try:
        file_bytes = np.fromfile(image_path, dtype=np.uint8)
        img = cv2.imdecode(file_bytes, cv2.IMREAD_COLOR)
    except Exception:
        img = None

    if img is None:
        raise Exception(
            f"Le fichier '{image_path}' existe mais n'a pas pu être "
            f"décodé comme image (format non supporté ou fichier "
            f"corrompu)."
        )

    # --- Redimensionnement ---
    h, w = img.shape[:2]
    scale = max_dimension / max(h, w)
    if scale < 1:
        img = cv2.resize(
            img,
            (int(w * scale), int(h * scale)),
            interpolation=cv2.INTER_AREA
        )

    # --- Prétraitement ---
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 50, 150)

    # Dilatation légère : reconnecte les petits trous dans les contours
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2, 2))
    edges = cv2.dilate(edges, kernel, iterations=1)

    contours, _ = cv2.findContours(
        edges,
        cv2.RETR_LIST,           # garde aussi les détails internes (yeux, etc.)
        cv2.CHAIN_APPROX_SIMPLE
    )

    contours = _dedupe_contours(contours)

    paths = []
    img_h, img_w = edges.shape[:2]
    watermark_bands = _detect_watermark_bands(contours, img_w, img_h)

    for contour in contours:

        if len(contour) < 3:
            continue

        if _in_excluded_band(contour, watermark_bands):
            continue

        perimeter = cv2.arcLength(contour, closed=True)

        # Ignore les petits contours parasites (texte, bruit, watermark)
        if perimeter < min_perimeter:
            continue

        # --- Simplification du contour (réduit fortement le nb de points) ---
        epsilon = epsilon_factor * perimeter
        approx = cv2.approxPolyDP(contour, epsilon, closed=True)

        points = [(int(p[0][0]), int(p[0][1])) for p in approx]

        if len(points) > 2:
            paths.append(points)

    return paths


def get_drawing_bounds(paths):
    """
    Calcule la boîte englobante (largeur, hauteur) de l'ensemble des
    tracés, utile pour mettre à l'échelle vers la zone de destination.
    """
    all_x = [x for path in paths for x, y in path]
    all_y = [y for path in paths for x, y in path]

    if not all_x or not all_y:
        return 0, 0

    return max(all_x) - min(all_x), max(all_y) - min(all_y)


def order_paths_greedy(paths):
    """
    Réordonne les tracés pour minimiser les déplacements "à vide" de
    la souris entre deux tracés (heuristique du plus proche voisin).

    Par défaut, l'ordre des tracés vient de cv2.findContours, qui ne
    tient absolument pas compte de la position : deux tracés voisins
    à l'écran peuvent se retrouver aux deux extrémités de la liste,
    ce qui fait faire à la souris de grands allers-retours inutiles
    (donc un dessin plus lent, avec plus de risques de traits
    parasites entre deux tracés en mode "line").

    On part du premier tracé, puis on choisit à chaque étape le
    tracé restant dont une extrémité (début OU fin) est la plus
    proche du point courant. On peut aussi retourner un tracé
    (le parcourir à l'envers) si c'est sa fin qui est la plus proche,
    pour éviter un saut inutile jusqu'à son début.

    Args:
        paths (list[list[tuple[int,int]]]): tracés à réordonner.

    Returns:
        list[list[tuple[int,int]]]: mêmes tracés, réordonnés (et
        éventuellement inversés individuellement).
    """
    remaining = [list(p) for p in paths if p]
    if not remaining:
        return []

    ordered = [remaining.pop(0)]
    current_x, current_y = ordered[0][-1]

    def dist2(a, b):
        return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2

    while remaining:
        best_idx = None
        best_dist = None
        best_reversed = False

        for idx, path in enumerate(remaining):
            d_start = dist2((current_x, current_y), path[0])
            d_end = dist2((current_x, current_y), path[-1])

            if best_dist is None or d_start < best_dist:
                best_dist, best_idx, best_reversed = d_start, idx, False
            if d_end < best_dist:
                best_dist, best_idx, best_reversed = d_end, idx, True

        path = remaining.pop(best_idx)
        if best_reversed:
            path = list(reversed(path))

        ordered.append(path)
        current_x, current_y = path[-1]

    return ordered


def text_to_lines(text, font_size=150, font_path=None,
                   epsilon_factor=0.006, min_perimeter=4):
    """
    Convertit un texte en une liste de tracés (contours des lettres),
    exploitables exactement comme ceux issus de image_to_lines().

    Principe : on dessine le texte en noir sur fond blanc avec Pillow
    (comme un rendu vectoriel classique, sans passer par une police
    vectorielle "pure"), puis on réutilise la même détection de
    contours qu'une image classique. Ça donne, pour chaque lettre,
    son contour extérieur ET ses "trous" (le rond d'un "o", d'un "a",
    d'un "e"...), puisqu'on utilise cv2.RETR_LIST comme pour les
    images.

    Args:
        text (str): texte à convertir.
        font_size (int): taille de police en pixels.
        font_path (str | None): chemin vers un fichier .ttf/.otf.
            Si None, tente quelques polices système courantes, puis
            se rabat sur la police par défaut de Pillow (peu
            détaillée, à éviter si possible).
        epsilon_factor (float): simplification des contours, comme
            dans image_to_lines(). Une police a des courbes plus
            franches qu'une photo, donc une valeur plus élevée que
            pour une image convient généralement mieux.
        min_perimeter (float): ignore les tout petits contours
            parasites (poussière d'antialiasing, ponctuation isolée
            trop petite).

    Returns:
        list[list[tuple[int, int]]]: liste de tracés, un par lettre
        (et ses éventuels "trous" internes), dans l'ordre naturel de
        détection (utilise order_paths_greedy() ensuite si tu veux
        un ordre optimisé pour le dessin).
    """
    from PIL import Image, ImageDraw, ImageFont

    if not text.strip():
        raise Exception("Le texte est vide.")

    # --- Chargement de la police ---
    font = None
    candidates = []
    if font_path:
        candidates.append(font_path)
    candidates += [
        "arial.ttf", "Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
    ]
    for candidate in candidates:
        try:
            font = ImageFont.truetype(candidate, font_size)
            break
        except Exception:
            continue
    if font is None:
        # Rabattement : police par défaut Pillow (bitmap, peu de détail)
        font = ImageFont.load_default()

    # --- Rendu du texte sur un canevas blanc ---
    # On fait un premier rendu "de mesure" sur un petit canevas pour
    # connaître la taille réelle du texte, puis on redessine sur un
    # canevas à la bonne taille avec une marge.
    tmp_img = Image.new("L", (10, 10), color=255)
    tmp_draw = ImageDraw.Draw(tmp_img)
    bbox = tmp_draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    margin = max(10, font_size // 5)
    img_w = text_w + 2 * margin
    img_h = text_h + 2 * margin

    img = Image.new("L", (img_w, img_h), color=255)
    draw = ImageDraw.Draw(img)
    draw.text((margin - bbox[0], margin - bbox[1]), text, font=font, fill=0)

    # --- Détection des contours (texte = noir/blanc pur, pas besoin
    # de Canny : un simple seuillage suffit et donne des contours
    # plus propres). ---
    gray = np.array(img)
    _, binary = cv2.threshold(gray, 127, 255, cv2.THRESH_BINARY_INV)

    contours, _ = cv2.findContours(
        binary,
        cv2.RETR_LIST,          # garde les trous internes (o, a, e...)
        cv2.CHAIN_APPROX_SIMPLE
    )

    paths = []
    for contour in contours:
        if len(contour) < 3:
            continue

        perimeter = cv2.arcLength(contour, closed=True)
        if perimeter < min_perimeter:
            continue

        epsilon = epsilon_factor * perimeter
        approx = cv2.approxPolyDP(contour, epsilon, closed=True)

        points = [(int(p[0][0]), int(p[0][1])) for p in approx]
        if len(points) > 2:
            paths.append(points)

    if not paths:
        raise Exception(
            "Aucun contour détecté pour ce texte (police trop petite, "
            "ou texte composé uniquement d'espaces ?)."
        )

    return paths