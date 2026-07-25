"""
image_search.py
Moteur de recherche d'images en ligne pour Dotaris.

Permet de chercher des images sur Internet à partir d'un mot-clé et
d'obtenir une liste de résultats (titre, URL de l'image, miniature,
source), pour ensuite laisser l'utilisateur choisir celle qu'il veut
utiliser comme source de dessin.

IMPORTANT — Aucune image n'est jamais utilisée automatiquement :
la sélection et le téléchargement de l'image définitive doivent
toujours être validés explicitement par l'utilisateur (voir gui.py,
onglet "Recherche en ligne", qui affiche une boîte de confirmation
avant tout téléchargement), car ces images proviennent d'Internet et
leur usage peut être soumis au droit d'auteur.

Dépendances supplémentaires (à installer en plus des autres
dépendances du projet) :
    pip install ddgs requests pillow
"""

import io

import requests

try:
    # Nom actuel du paquet.
    from ddgs import DDGS
    _DDGS_AVAILABLE = True
except ImportError:
    try:
        # Ancien nom du paquet (duckduckgo_search), gardé en repli
        # pour compatibilité si l'utilisateur a une installation plus
        # ancienne.
        from duckduckgo_search import DDGS
        _DDGS_AVAILABLE = True
    except ImportError:
        _DDGS_AVAILABLE = False

USER_AGENT = "Mozilla/5.0 (compatible; Dotaris/1.0; +image-search)"
REQUEST_TIMEOUT = 12


def is_available():
    """
    Indique si la recherche d'images en ligne est utilisable (paquet
    de recherche installé). L'appelant (gui.py) doit vérifier ceci
    avant de proposer la fonctionnalité, pour afficher un message
    clair plutôt qu'une erreur brute si la dépendance manque.
    """
    return _DDGS_AVAILABLE


def search_images_online(query, max_results=15, safesearch="moderate"):
    """
    Recherche des images en ligne correspondant à `query`.

    Args:
        query (str): terme(s) de recherche.
        max_results (int): nombre maximum de résultats à renvoyer.
        safesearch (str): "on", "moderate" ou "off".

    Returns:
        list[dict]: liste de résultats, chacun avec les clés
        "title", "image_url", "thumbnail_url", "source", "width",
        "height".

    Raises:
        Exception: si la dépendance de recherche n'est pas installée,
        si la recherche échoue, ou si aucun résultat n'est trouvé.
    """
    if not query or not query.strip():
        raise Exception("Le terme de recherche est vide.")

    if not _DDGS_AVAILABLE:
        raise Exception(
            "La recherche d'images en ligne nécessite le paquet "
            "'ddgs' (installe-le avec : pip install ddgs)."
        )

    results = []
    try:
        with DDGS() as ddgs:
            raw_results = ddgs.images(
                query, safesearch=safesearch, max_results=max_results)
            for r in raw_results:
                image_url = r.get("image")
                if not image_url:
                    continue
                results.append({
                    "title": (r.get("title") or query).strip(),
                    "image_url": image_url,
                    "thumbnail_url": r.get("thumbnail") or image_url,
                    "source": r.get("source") or r.get("url") or "",
                    "width": r.get("width"),
                    "height": r.get("height"),
                })
    except Exception as e:
        raise Exception(f"Échec de la recherche d'images : {e}")

    if not results:
        raise Exception("Aucun résultat trouvé pour cette recherche.")

    return results


def fetch_bytes(url, timeout=REQUEST_TIMEOUT):
    """Télécharge le contenu brut d'une URL (utilisé pour les
    miniatures ET pour les images complètes)."""
    headers = {"User-Agent": USER_AGENT}
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def download_image(url, dest_path, timeout=REQUEST_TIMEOUT):
    """
    Télécharge une image depuis `url` et l'enregistre dans
    `dest_path`, après avoir vérifié que le contenu téléchargé est
    bien une image valide (évite d'enregistrer, par exemple, une page
    d'erreur HTML sous une extension .png si le lien est mort).

    Args:
        url (str): URL de l'image complète à télécharger.
        dest_path (str): chemin de destination sur le disque.
        timeout (float): délai maximum en secondes pour la requête.

    Returns:
        str: dest_path, en cas de succès.

    Raises:
        Exception: en cas d'échec réseau ou de contenu invalide.
    """
    from PIL import Image

    data = fetch_bytes(url, timeout=timeout)

    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
    except Exception:
        raise Exception(
            "Le contenu téléchargé ne semble pas être une image "
            "valide (lien mort, page d'erreur, format non supporté...)."
        )

    with open(dest_path, "wb") as f:
        f.write(data)

    return dest_path