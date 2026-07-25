# main.py — Dotaris (mode console)
#
# Pour la recherche d'images en ligne (avec confirmation avant
# utilisation), lance plutôt gui.py, qui a un onglet dédié
# "Recherche en ligne". Ce script console utilise uniquement un
# fichier image local (variable IMAGE ci-dessous).

import os
import threading

from image_processing import (
    image_to_lines,
    get_drawing_bounds,
    order_paths_greedy,
)
from mouse_draw import draw, calibrate_zone_two_points, scale_to_fit_zone, estimate_draw_time


# --- Paramètres ---
# Remplace par le nom EXACT de ton image (dans le même dossier que ce
# script), ou par un chemin complet, ex: r"C:\Users\toi\Images\photo.png"
IMAGE = "test.png"

# Résolution d'analyse : plus grand = plus de détails détectés, mais
# plus lent à analyser et plus de points à dessiner.
MAX_DIMENSION = 400

# Simplification des contours : plus petit = tracés plus fidèles
# (plus de points), plus grand = tracés plus simplifiés (plus rapide,
# moins précis).
EPSILON_FACTOR = 0.0012

# Réordonne les tracés pour minimiser les déplacements à vide de la
# souris entre deux tracés (plus rapide, moins de traits parasites).
OPTIMIZE_PATH_ORDER = True

# Écartement entre points, en pixels de l'image analysée (avant mise
# à l'échelle vers l'écran). Si trop petit par rapport à l'épaisseur
# du pinceau utilisé dans le logiciel cible, les points se
# chevauchent et le résultat ressemble à un trait continu au lieu de
# points distincts. Augmente cette valeur (ex : 20-30) pour un effet
# "pointillé" bien visible à l'écran.
POINT_SPACING = 15

# Si la durée estimée dépasse ce seuil (en secondes), on demande une
# confirmation explicite avant de lancer le dessin, pour éviter un
# lancement accidentel sur un dessin qui va prendre très longtemps.
CONFIRM_THRESHOLD_SECONDS = 15 * 60


def main():

    if not os.path.isfile(IMAGE):
        print(f"❌ Fichier introuvable : '{IMAGE}'")
        print(f"   Dossier courant : {os.getcwd()}")
        print(f"   Modifie la variable IMAGE en haut de main.py pour "
              f"pointer vers le nom exact de ton fichier, ou lance "
              f"gui.py qui a un sélecteur de fichier.")
        return

    print("Analyse de l'image...")
    paths = image_to_lines(IMAGE, max_dimension=MAX_DIMENSION,
                            epsilon_factor=EPSILON_FACTOR)
    print("Nombre de traits détectés :", len(paths))

    if not paths:
        print("Aucun contour détecté, arrêt.")
        return

    if OPTIMIZE_PATH_ORDER:
        print("Optimisation de l'ordre des tracés...")
        paths = order_paths_greedy(paths)

    # --- Calibration à deux points de la zone de dessin ---
    # L'utilisateur positionne lui-même la souris sur les deux coins
    # opposés du canevas cible (ex : la feuille blanche dans Paint),
    # ce qui donne à la fois la position ET la taille réelle de la
    # zone disponible.
    zone_x1, zone_y1, zone_x2, zone_y2 = calibrate_zone_two_points()
    zone_w = zone_x2 - zone_x1
    zone_h = zone_y2 - zone_y1

    # --- Calcul automatique de l'échelle pour remplir la zone ---
    width, height = get_drawing_bounds(paths)
    scale = scale_to_fit_zone(width, height, zone_w, zone_h)
    print(f"Taille détectée : {width}x{height}px -> échelle {scale:.3f}")
    print(f"Zone calibrée : {zone_w}x{zone_h}px")

    # --- Estimation du temps de dessin ---
    estimated = estimate_draw_time(paths, scale=scale, point_spacing=POINT_SPACING)
    minutes, seconds = divmod(int(estimated), 60)
    print(f"Durée estimée : ~{minutes} min {seconds:02d} s")

    if estimated > CONFIRM_THRESHOLD_SECONDS:
        reponse = input(
            f"⚠️  Ce dessin va prendre environ {minutes} min {seconds:02d} s, "
            f"c'est plus que le seuil configuré "
            f"({CONFIRM_THRESHOLD_SECONDS // 60} min). "
            f"Continuer quand même ? (o/n) : "
        ).strip().lower()
        if reponse not in ("o", "oui", "y", "yes"):
            print("Dessin annulé.")
            return

    print("Astuce : appuie sur Échap à tout moment pour arrêter le dessin, "
          "ou sur Espace pour mettre en pause / reprendre.")

    draw(
        paths,
        zone_x1,
        zone_y1,
        scale=scale,
        countdown=3,
        point_spacing=POINT_SPACING,
        stop_event=threading.Event(),
        pause_event=threading.Event(),
    )


if __name__ == "__main__":
    main()