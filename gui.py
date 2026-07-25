"""
gui.py
Interface graphique de Dotaris (Tkinter, thème sombre).

Permet de :
- choisir une image, saisir un texte, OU rechercher une image en
  ligne à reproduire (onglet "Recherche en ligne", avec confirmation
  explicite avant toute utilisation de l'image trouvée)
- régler les paramètres d'analyse (résolution, détail des contours)
  et de dessin (mode, vitesse, écartement des points)
- prévisualiser les tracés détectés avant de dessiner pour de vrai
- calibrer la zone de dessin à deux points (coin haut-gauche + coin
  bas-droit), avec mise à l'échelle automatique pour remplir la zone
- estimer la durée du dessin avant de le lancer
- lancer / mettre en pause / arrêter le dessin sans geler l'interface
  (thread séparé), avec raccourcis clavier globaux (Échap / Espace)
- suivre la progression dans un journal en direct

Architecture pensée pour être étendue : l'onglet "Base de données"
est un emplacement réservé pour un futur mode du projet (voir
architecture Dotaris).
"""

import os
import io
import tempfile
import threading
import queue
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk

from image_processing import (
    image_to_lines,
    get_drawing_bounds,
    order_paths_greedy,
    text_to_lines,
)
from mouse_draw import (
    draw,
    get_mouse_position,
    scale_to_fit_zone,
    estimate_draw_time,
)
import image_search


# ---------------------------------------------------------------- #
# Palette (thème sombre)
# ---------------------------------------------------------------- #
BG = "#1e1e1e"
BG_PANEL = "#262626"
BG_CANVAS = "#141414"
FG = "#eaeaea"
FG_MUTED = "#9a9a9a"
ACCENT = "#4da3ff"
ACCENT_DARK = "#2d6fb8"
DANGER = "#e05555"
OK = "#3ecf6e"
WARN = "#e0b355"
FONT = ("Segoe UI", 10)
FONT_BOLD = ("Segoe UI", 11, "bold")
FONT_TITLE = ("Segoe UI", 16, "bold")


class DotarisGUI:

    def __init__(self, root):
        self.root = root
        self.root.title("Dotaris")
        self.root.configure(bg=BG)
        self.root.geometry("680x760")
        self.root.minsize(560, 420)

        # Tracés actuellement actifs (venant du dernier "Analyser",
        # "Générer" ou "Utiliser cette image" cliqué), en coordonnées
        # "image" (avant échelle).
        self.current_paths = None
        self.current_source = None  # "image", "texte" ou "recherche en ligne", pour les logs

        self.image_path = None

        # --- Recherche d'images en ligne ---
        self.search_results = []       # derniers résultats de recherche (dicts)
        self.search_thumb_refs = []    # garde une référence aux PhotoImage (sinon garbage collected)
        self._search_temp_dir = None   # dossier temporaire pour les images téléchargées

        # Calibration de la zone de dessin, à deux points.
        self.zone_p1 = None  # (x, y) coin supérieur-gauche
        self.zone_p2 = None  # (x, y) coin inférieur-droit

        self.log_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.draw_thread = None
        self.calib_step = 0  # 0 = rien en cours, 1 = attend coin 1, 2 = attend coin 2

        self._build_style()
        self._build_scrollable_container()
        self._build_layout()
        self._poll_log_queue()

    # ------------------------------------------------------------ #
    # Conteneur scrollable
    # ------------------------------------------------------------ #
    def _build_scrollable_container(self):
        """
        Enveloppe tout le contenu de la fenêtre dans un canvas + une
        scrollbar, pour pouvoir scroller quand la fenêtre est trop
        petite pour tout afficher d'un coup (beaucoup de panneaux,
        petits écrans, fenêtre redimensionnée en plus petit...).

        self.scroll_body devient le parent à utiliser pour tous les
        widgets construits dans _build_layout(), à la place de
        self.root directement.
        """
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True)

        self.scroll_canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(outer, orient="vertical",
                                   command=self.scroll_canvas.yview)
        self.scroll_canvas.configure(yscrollcommand=scrollbar.set)

        self.scroll_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.scroll_body = ttk.Frame(self.scroll_canvas, style="TFrame")
        self.scroll_window = self.scroll_canvas.create_window(
            (0, 0), window=self.scroll_body, anchor="nw")

        def _on_body_configure(event):
            # Met à jour la région scrollable pour couvrir tout le
            # contenu réel (qui peut grandir/rétrécir dynamiquement,
            # ex : quand on change d'onglet).
            self.scroll_canvas.configure(
                scrollregion=self.scroll_canvas.bbox("all"))

        def _on_canvas_configure(event):
            # Force le contenu à prendre toute la largeur du canvas,
            # sinon les widgets internes gardent leur largeur "au
            # contenu" et ça a l'air cassé sur les côtés.
            self.scroll_canvas.itemconfigure(self.scroll_window,
                                              width=event.width)

        self.scroll_body.bind("<Configure>", _on_body_configure)
        self.scroll_canvas.bind("<Configure>", _on_canvas_configure)

        # --- Molette de la souris ---
        # Windows/Mac envoient <MouseWheel> avec event.delta ; Linux
        # (X11) envoie <Button-4>/<Button-5> à la place. On gère les
        # deux pour que ça marche partout. On n'active le binding que
        # lorsque la souris est AU-DESSUS de la fenêtre, pour ne pas
        # voler le défilement d'autres fenêtres/applications.
        def _on_mousewheel(event):
            if event.num == 4:       # Linux, molette vers le haut
                delta = -1
            elif event.num == 5:     # Linux, molette vers le bas
                delta = 1
            else:                    # Windows / Mac
                delta = -1 if event.delta > 0 else 1
            self.scroll_canvas.yview_scroll(delta, "units")

        def _bind_mousewheel(event):
            self.scroll_canvas.bind_all("<MouseWheel>", _on_mousewheel)
            self.scroll_canvas.bind_all("<Button-4>", _on_mousewheel)
            self.scroll_canvas.bind_all("<Button-5>", _on_mousewheel)

        def _unbind_mousewheel(event):
            self.scroll_canvas.unbind_all("<MouseWheel>")
            self.scroll_canvas.unbind_all("<Button-4>")
            self.scroll_canvas.unbind_all("<Button-5>")

        self.scroll_canvas.bind("<Enter>", _bind_mousewheel)
        self.scroll_canvas.bind("<Leave>", _unbind_mousewheel)

    # ------------------------------------------------------------ #
    # Style
    # ------------------------------------------------------------ #
    def _build_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")

        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=BG_PANEL)
        style.configure("TLabel", background=BG, foreground=FG, font=FONT)
        style.configure("Panel.TLabel", background=BG_PANEL, foreground=FG,
                         font=FONT)
        style.configure("Muted.TLabel", background=BG_PANEL,
                         foreground=FG_MUTED, font=FONT)
        style.configure("Title.TLabel", background=BG, foreground=FG,
                         font=FONT_TITLE)
        style.configure("Section.TLabel", background=BG, foreground=ACCENT,
                         font=FONT_BOLD)
        style.configure("Estimate.TLabel", background=BG, foreground=WARN,
                         font=FONT_BOLD)

        style.configure("TRadiobutton", background=BG_PANEL, foreground=FG,
                         font=FONT)
        style.map("TRadiobutton",
                  background=[("active", BG_PANEL)],
                  foreground=[("active", ACCENT)])

        style.configure("TCheckbutton", background=BG_PANEL, foreground=FG,
                         font=FONT)
        style.map("TCheckbutton",
                  background=[("active", BG_PANEL)],
                  foreground=[("active", ACCENT)])

        style.configure("TEntry", fieldbackground="#333333",
                         foreground=FG, insertcolor=FG, borderwidth=0)

        style.configure("Accent.TButton", background=ACCENT, foreground="#0b0b0b",
                         font=FONT_BOLD, borderwidth=0, padding=8)
        style.map("Accent.TButton", background=[("active", ACCENT_DARK)])

        style.configure("Danger.TButton", background=DANGER, foreground="#0b0b0b",
                         font=FONT_BOLD, borderwidth=0, padding=8)
        style.map("Danger.TButton", background=[("active", "#a83c3c")])

        style.configure("Warn.TButton", background=WARN, foreground="#0b0b0b",
                         font=FONT_BOLD, borderwidth=0, padding=8)
        style.map("Warn.TButton", background=[("active", "#b8923f")])

        style.configure("Secondary.TButton", background="#3a3a3a",
                         foreground=FG, font=FONT, borderwidth=0, padding=6)
        style.map("Secondary.TButton", background=[("active", "#4a4a4a")])

        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=BG_PANEL, foreground=FG_MUTED,
                         font=FONT, padding=(14, 8))
        style.map("TNotebook.Tab",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", "#0b0b0b")])

    # ------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------ #
    def _build_layout(self):
        parent = self.scroll_body

        header = ttk.Frame(parent, style="TFrame")
        header.pack(fill="x", padx=20, pady=(18, 6))
        ttk.Label(header, text="🎨 Dotaris", style="Title.TLabel").pack(anchor="w")
        ttk.Label(header, text="Moteur de dessin automatique par souris",
                  style="TLabel", foreground=FG_MUTED).pack(anchor="w")

        # --- Notebook : sources de tracés (Image / Recherche / Texte / DB) ---
        notebook = ttk.Notebook(parent)
        notebook.pack(fill="x", padx=20, pady=(6, 0))

        image_tab = ttk.Frame(notebook, style="TFrame")
        search_tab = ttk.Frame(notebook, style="TFrame")
        text_tab = ttk.Frame(notebook, style="TFrame")
        db_tab = ttk.Frame(notebook, style="TFrame")

        notebook.add(image_tab, text="  Image  ")
        notebook.add(search_tab, text="  Recherche en ligne  ")
        notebook.add(text_tab, text="  Texte  ")
        notebook.add(db_tab, text="  Base de données  ")

        self.notebook = notebook

        self._build_image_tab(image_tab)
        self._build_search_tab(search_tab)
        self._build_text_tab(text_tab)
        self._build_placeholder_tab(db_tab, "Base de données",
                                     "Bibliothèque de modèles prêts à "
                                     "dessiner — à venir.")

        # --- Zone partagée : aperçu, calibration, paramètres, actions ---
        shared = ttk.Frame(parent, style="TFrame")
        shared.pack(fill="x", padx=20, pady=(4, 0))

        self._build_preview_panel(shared)
        self._build_zone_panel(shared)
        self._build_draw_params_panel(shared)
        self._build_actions(shared)

        # --- Journal (toujours visible, en bas, scrolle avec le reste) ---
        log_section = ttk.Frame(parent, style="TFrame")
        log_section.pack(fill="x", padx=20, pady=(10, 16))
        ttk.Label(log_section, text="JOURNAL", style="Section.TLabel").pack(anchor="w")

        log_frame = tk.Frame(log_section, bg=BG_PANEL)
        log_frame.pack(fill="both", pady=(4, 0))

        self.log_text = tk.Text(log_frame, height=8, bg="#141414", fg="#c7c7c7",
                                 insertbackground=FG, font=("Consolas", 9),
                                 borderwidth=0, padx=10, pady=8, wrap="word")
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.configure(state="disabled")

    def _build_placeholder_tab(self, parent, title, message):
        wrap = ttk.Frame(parent, style="TFrame")
        wrap.pack(fill="both", expand=True, pady=60)
        ttk.Label(wrap, text=title, style="Section.TLabel").pack()
        ttk.Label(wrap, text=message, style="TLabel",
                  foreground=FG_MUTED).pack(pady=(6, 0))

    # ------------------------------------------------------------ #
    # Onglet Image
    # ------------------------------------------------------------ #
    def _build_image_tab(self, parent):
        panel1 = self._panel(parent, "IMAGE À REPRODUIRE")

        row = ttk.Frame(panel1, style="Panel.TFrame")
        row.pack(fill="x", pady=(6, 0))
        self.image_label = ttk.Label(row, text="Aucune image sélectionnée",
                                      style="Muted.TLabel")
        self.image_label.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Parcourir...", style="Secondary.TButton",
                   command=self.on_browse_image).pack(side="right")

        # Résolution d'analyse
        res_row = ttk.Frame(panel1, style="Panel.TFrame")
        res_row.pack(fill="x", pady=6)
        ttk.Label(res_row, text="Résolution d'analyse (px) :",
                  style="Panel.TLabel").pack(side="left")
        self.max_dim_var = tk.StringVar(value="400")
        ttk.Entry(res_row, textvariable=self.max_dim_var, width=8,
                  style="TEntry").pack(side="left", padx=(12, 0))

        # Détail des contours (epsilon_factor, exprimé en "niveau" 1-10
        # pour rester lisible : 1 = très détaillé, 10 = très simplifié)
        detail_row = ttk.Frame(panel1, style="Panel.TFrame")
        detail_row.pack(fill="x", pady=6)
        ttk.Label(detail_row, text="Niveau de détail (1=fin, 10=simplifié) :",
                  style="Panel.TLabel").pack(side="left")
        self.detail_var = tk.StringVar(value="3")
        ttk.Entry(detail_row, textvariable=self.detail_var, width=6,
                  style="TEntry").pack(side="left", padx=(12, 0))

        ttk.Label(panel1,
                  text="Résolution plus haute = plus fidèle mais plus de "
                       "points (plus lent à dessiner). Détail plus fin = "
                       "contours plus proches de l'original mais aussi "
                       "plus de points.",
                  style="Muted.TLabel", wraplength=600,
                  justify="left").pack(anchor="w", pady=(4, 0))

        ttk.Button(panel1, text="🔍  Analyser l'image", style="Accent.TButton",
                   command=self.on_analyze_image).pack(fill="x", pady=(10, 0))

    # ------------------------------------------------------------ #
    # Onglet Recherche en ligne
    # ------------------------------------------------------------ #
    def _build_search_tab(self, parent):
        panel1 = self._panel(parent, "RECHERCHE D'IMAGES EN LIGNE")

        row = ttk.Frame(panel1, style="Panel.TFrame")
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Recherche :", style="Panel.TLabel").pack(side="left")
        self.search_query_var = tk.StringVar(value="")
        search_entry = ttk.Entry(row, textvariable=self.search_query_var,
                                  style="TEntry")
        search_entry.pack(side="left", fill="x", expand=True, padx=(10, 10))
        search_entry.bind("<Return>", lambda e: self.on_search_images())
        self.search_button = ttk.Button(row, text="🔎  Rechercher",
                                         style="Secondary.TButton",
                                         command=self.on_search_images)
        self.search_button.pack(side="right")

        count_row = ttk.Frame(panel1, style="Panel.TFrame")
        count_row.pack(fill="x", pady=6)
        ttk.Label(count_row, text="Nombre de résultats :",
                  style="Panel.TLabel").pack(side="left")
        self.search_count_var = tk.StringVar(value="12")
        ttk.Entry(count_row, textvariable=self.search_count_var, width=6,
                  style="TEntry").pack(side="left", padx=(12, 0))

        ttk.Label(panel1,
                  text="⚠️ Ces images proviennent d'Internet (recherche "
                       "d'images en ligne). Aucune image n'est jamais "
                       "utilisée automatiquement : une confirmation "
                       "explicite est toujours demandée avant qu'une "
                       "image sélectionnée soit téléchargée et utilisée "
                       "pour le dessin. Vérifie que tu as le droit "
                       "d'utiliser l'image choisie (droits d'auteur / "
                       "licence).",
                  style="Muted.TLabel", wraplength=600,
                  justify="left").pack(anchor="w", pady=(4, 0))

        self.search_status_label = ttk.Label(
            panel1, text="Aucune recherche effectuée.", style="Muted.TLabel")
        self.search_status_label.pack(anchor="w", pady=(8, 0))

        # --- Résultats (grille de miniatures, scrollable) ---
        results_wrap = tk.Frame(panel1, bg=BG_CANVAS)
        results_wrap.pack(fill="x", pady=(8, 0))

        self.search_canvas = tk.Canvas(results_wrap, bg=BG_CANVAS, height=260,
                                        highlightthickness=0)
        results_scrollbar = ttk.Scrollbar(results_wrap, orient="vertical",
                                           command=self.search_canvas.yview)
        self.search_canvas.configure(yscrollcommand=results_scrollbar.set)

        self.search_canvas.pack(side="left", fill="both", expand=True)
        results_scrollbar.pack(side="right", fill="y")

        self.search_results_frame = tk.Frame(self.search_canvas, bg=BG_CANVAS)
        self.search_results_window = self.search_canvas.create_window(
            (0, 0), window=self.search_results_frame, anchor="nw")

        def _on_results_configure(event):
            self.search_canvas.configure(
                scrollregion=self.search_canvas.bbox("all"))

        def _on_search_canvas_configure(event):
            self.search_canvas.itemconfigure(self.search_results_window,
                                              width=event.width)

        self.search_results_frame.bind("<Configure>", _on_results_configure)
        self.search_canvas.bind("<Configure>", _on_search_canvas_configure)

    # ------------------------------------------------------------ #
    # Onglet Texte
    # ------------------------------------------------------------ #
    def _build_text_tab(self, parent):
        panel1 = self._panel(parent, "TEXTE À REPRODUIRE")

        ttk.Label(panel1, text="Texte :", style="Panel.TLabel").pack(anchor="w")
        self.text_var = tk.StringVar(value="")
        ttk.Entry(panel1, textvariable=self.text_var, style="TEntry").pack(
            fill="x", pady=(4, 0))

        size_row = ttk.Frame(panel1, style="Panel.TFrame")
        size_row.pack(fill="x", pady=6)
        ttk.Label(size_row, text="Taille de police (px) :",
                  style="Panel.TLabel").pack(side="left")
        self.font_size_var = tk.StringVar(value="150")
        ttk.Entry(size_row, textvariable=self.font_size_var, width=8,
                  style="TEntry").pack(side="left", padx=(12, 0))

        ttk.Label(panel1,
                  text="Le texte est rendu comme une image puis converti "
                       "en tracés (contours des lettres, y compris les "
                       "\"trous\" d'un o, d'un a...), donc les mêmes "
                       "réglages de dessin (mode, vitesse...) s'appliquent.",
                  style="Muted.TLabel", wraplength=600,
                  justify="left").pack(anchor="w", pady=(4, 0))

        ttk.Button(panel1, text="✏️  Générer le texte", style="Accent.TButton",
                   command=self.on_generate_text).pack(fill="x", pady=(10, 0))

    # ------------------------------------------------------------ #
    # Aperçu
    # ------------------------------------------------------------ #
    def _build_preview_panel(self, parent):
        panel = self._panel(parent, "APERÇU")

        self.preview_canvas = tk.Canvas(panel, bg=BG_CANVAS, height=220,
                                         highlightthickness=0)
        self.preview_canvas.pack(fill="x", pady=(4, 0))

        self.preview_info = ttk.Label(panel, text="Aucun tracé généré pour l'instant.",
                                       style="Muted.TLabel")
        self.preview_info.pack(anchor="w", pady=(6, 0))

    def _render_preview(self, paths):
        canvas = self.preview_canvas
        canvas.delete("all")

        if not paths:
            return

        canvas.update_idletasks()
        canvas_w = max(canvas.winfo_width(), 100)
        canvas_h = max(canvas.winfo_height(), 100)
        margin = 12

        all_x = [x for path in paths for x, y in path]
        all_y = [y for path in paths for x, y in path]
        min_x, max_x = min(all_x), max(all_x)
        min_y, max_y = min(all_y), max(all_y)
        w = max(max_x - min_x, 1)
        h = max(max_y - min_y, 1)

        scale = min((canvas_w - 2 * margin) / w, (canvas_h - 2 * margin) / h)
        offset_x = (canvas_w - w * scale) / 2
        offset_y = (canvas_h - h * scale) / 2

        for path in paths:
            if len(path) < 2:
                continue
            coords = []
            for x, y in path:
                px = offset_x + (x - min_x) * scale
                py = offset_y + (y - min_y) * scale
                coords.extend([px, py])
            canvas.create_line(*coords, fill=ACCENT, width=1)

    # ------------------------------------------------------------ #
    # Zone de dessin (calibration à 2 points)
    # ------------------------------------------------------------ #
    def _build_zone_panel(self, parent):
        panel = self._panel(parent, "ZONE DE DESSIN")

        calib_row = ttk.Frame(panel, style="Panel.TFrame")
        calib_row.pack(fill="x", pady=6)
        self.zone_label = ttk.Label(calib_row, text="Zone non calibrée",
                                     style="Muted.TLabel")
        self.zone_label.pack(side="left", fill="x", expand=True)
        self.calib_button = ttk.Button(calib_row, text="Calibrer (2 coins)",
                                        style="Secondary.TButton",
                                        command=self.on_calibrate)
        self.calib_button.pack(side="right")

        ttk.Label(panel,
                  text="1) Place la souris sur le coin SUPÉRIEUR-GAUCHE de "
                       "la zone de dessin (ex : coin de la feuille dans "
                       "Paint), clique \"Calibrer\", attends le décompte. "
                       "2) Fais pareil pour le coin INFÉRIEUR-DROIT. "
                       "L'échelle est ensuite calculée automatiquement "
                       "pour remplir cette zone.",
                  style="Muted.TLabel", wraplength=600,
                  justify="left").pack(anchor="w", pady=(4, 0))

        margin_row = ttk.Frame(panel, style="Panel.TFrame")
        margin_row.pack(fill="x", pady=6)
        ttk.Label(margin_row, text="Marge dans la zone (%) :",
                  style="Panel.TLabel").pack(side="left")
        self.margin_var = tk.StringVar(value="5")
        ttk.Entry(margin_row, textvariable=self.margin_var, width=6,
                  style="TEntry").pack(side="left", padx=(12, 0))

    # ------------------------------------------------------------ #
    # Paramètres de dessin (communs Image / Texte)
    # ------------------------------------------------------------ #
    def _build_draw_params_panel(self, parent):
        panel = self._panel(parent, "PARAMÈTRES DE DESSIN")

        ttk.Label(panel,
                  text="Mode de dessin : Points (clic net à chaque "
                       "position) — le plus fiable avec Paint et la "
                       "plupart des logiciels.",
                  style="Panel.TLabel").pack(anchor="w", pady=6)

        speed_row = ttk.Frame(panel, style="Panel.TFrame")
        speed_row.pack(fill="x", pady=6)
        ttk.Label(speed_row, text="Vitesse :", style="Panel.TLabel").pack(side="left")
        self.speed_var = tk.StringVar(value="normal")
        for label, val in [("Lent", "slow"), ("Normal", "normal"), ("Rapide", "fast")]:
            ttk.Radiobutton(speed_row, text=label, variable=self.speed_var,
                             value=val).pack(side="left", padx=(12, 0))

        spacing_row = ttk.Frame(panel, style="Panel.TFrame")
        spacing_row.pack(fill="x", pady=6)
        ttk.Label(spacing_row, text="Écartement des points (px écran) :",
                  style="Panel.TLabel").pack(side="left")
        self.spacing_var = tk.StringVar(value="15")
        ttk.Entry(spacing_row, textvariable=self.spacing_var, width=8,
                  style="TEntry").pack(side="left", padx=(12, 0))
        ttk.Label(panel,
                  text="⚠️ Si l'écartement est trop petit par rapport à "
                       "l'épaisseur du pinceau choisi dans Paint, les "
                       "points se chevauchent et le résultat ressemble à "
                       "un trait continu au lieu de points distincts. "
                       "Augmente cette valeur (ex : 20-30) pour un effet "
                       "\"pointillé\" bien visible.",
                  style="Muted.TLabel", wraplength=600,
                  justify="left").pack(anchor="w", pady=(2, 0))

        self.optimize_order_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(panel, text="Optimiser l'ordre des tracés "
                                     "(réduit les déplacements à vide)",
                        variable=self.optimize_order_var,
                        command=self._update_estimate).pack(anchor="w", pady=(4, 0))

        threshold_row = ttk.Frame(panel, style="Panel.TFrame")
        threshold_row.pack(fill="x", pady=6)
        ttk.Label(threshold_row, text="Demander confirmation si durée > (min) :",
                  style="Panel.TLabel").pack(side="left")
        self.confirm_threshold_var = tk.StringVar(value="15")
        ttk.Entry(threshold_row, textvariable=self.confirm_threshold_var, width=6,
                  style="TEntry").pack(side="left", padx=(12, 0))

        self.estimate_label = ttk.Label(panel, text="Durée estimée : —",
                                         style="Estimate.TLabel")
        self.estimate_label.pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------------------ #
    # Actions (start / pause / stop)
    # ------------------------------------------------------------ #
    def _build_actions(self, parent):
        actions = ttk.Frame(parent, style="TFrame")
        actions.pack(fill="x", pady=(10, 0))

        self.start_button = ttk.Button(actions, text="▶  Lancer le dessin",
                                        style="Accent.TButton",
                                        command=self.on_start)
        self.start_button.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.pause_button = ttk.Button(actions, text="⏸  Pause",
                                        style="Warn.TButton",
                                        command=self.on_toggle_pause, state="disabled")
        self.pause_button.pack(side="left", fill="x", expand=True, padx=6)

        self.stop_button = ttk.Button(actions, text="⏹  Arrêter",
                                       style="Danger.TButton",
                                       command=self.on_stop, state="disabled")
        self.stop_button.pack(side="right", fill="x", expand=True, padx=(6, 0))

        ttk.Label(parent,
                  text="Astuce sécurité : à tout moment, appuie sur Échap "
                       "pour arrêter ou sur Espace pour pause/reprise (même "
                       "si la fenêtre cible a le focus), ou déplace la "
                       "souris dans un coin de l'écran pour un arrêt "
                       "d'urgence immédiat.",
                  style="TLabel", foreground=FG_MUTED,
                  wraplength=620, justify="left").pack(anchor="w", pady=(10, 0))

    def _panel(self, parent, title):
        wrap = ttk.Frame(parent, style="TFrame")
        wrap.pack(fill="x", pady=(10, 0))
        ttk.Label(wrap, text=title, style="Section.TLabel").pack(anchor="w")

        panel = tk.Frame(wrap, bg=BG_PANEL)
        panel.pack(fill="x", pady=(6, 0))
        inner = ttk.Frame(panel, style="Panel.TFrame")
        inner.pack(fill="x", padx=14, pady=10)
        return inner

    # ------------------------------------------------------------ #
    # Logging thread-safe
    # ------------------------------------------------------------ #
    def log(self, message):
        """Peut être appelé depuis n'importe quel thread."""
        self.log_queue.put(str(message))

    def _poll_log_queue(self):
        while not self.log_queue.empty():
            msg = self.log_queue.get_nowait()
            self.log_text.configure(state="normal")
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self.root.after(100, self._poll_log_queue)

    # ------------------------------------------------------------ #
    # Lecture des paramètres partagés (vitesse -> délais pyautogui)
    # ------------------------------------------------------------ #
    def _speed_presets(self):
        return {
            "slow": dict(move_duration=0.05, click_pause=0.04),
            "normal": dict(move_duration=0.02, click_pause=0.02),
            "fast": dict(move_duration=0.0, click_pause=0.01),
        }

    def _current_zone_size(self):
        if self.zone_p1 is None or self.zone_p2 is None:
            return None, None
        x1, y1 = self.zone_p1
        x2, y2 = self.zone_p2
        return abs(x2 - x1), abs(y2 - y1)

    def _compute_scale(self):
        """Échelle pour remplir la zone calibrée (avec marge), ou 1.0
        si la zone n'est pas encore calibrée."""
        if not self.current_paths:
            return 1.0
        zone_w, zone_h = self._current_zone_size()
        if not zone_w or not zone_h:
            return 1.0
        try:
            margin_pct = max(0.0, float(self.margin_var.get())) / 100.0
        except ValueError:
            margin_pct = 0.05
        zone_w *= (1 - margin_pct)
        zone_h *= (1 - margin_pct)
        width, height = get_drawing_bounds(self.current_paths)
        return scale_to_fit_zone(width, height, zone_w, zone_h)

    def _update_estimate(self):
        if not self.current_paths:
            self.estimate_label.configure(text="Durée estimée : —")
            return

        paths = self.current_paths
        if self.optimize_order_var.get():
            # Ne réordonne pas self.current_paths ici (coûteux à
            # refaire à chaque frappe) : l'ordre réel est appliqué au
            # lancement du dessin. L'estimation de durée n'est pas
            # affectée par l'ORDRE des tracés, seulement par leur
            # nombre de points, donc pas besoin de réordonner pour
            # estimer.
            pass

        try:
            spacing = max(1, float(self.spacing_var.get()))
        except ValueError:
            spacing = 6

        scale = self._compute_scale()
        speed = self._speed_presets()[self.speed_var.get()]
        image_space_spacing = spacing / scale if scale else spacing

        estimated = estimate_draw_time(
            paths, scale=scale,
            point_spacing=image_space_spacing, countdown=3, **speed
        )
        minutes, seconds = divmod(int(estimated), 60)
        self.estimate_label.configure(
            text=f"Durée estimée : ~{minutes} min {seconds:02d} s "
                 f"({len(paths)} tracés)")

    # ------------------------------------------------------------ #
    # Callbacks : Image
    # ------------------------------------------------------------ #
    def on_browse_image(self):
        path = filedialog.askopenfilename(
            title="Choisir une image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp"), ("Tous les fichiers", "*.*")]
        )
        if not path:
            return
        self.image_path = path
        self.image_label.configure(text=os.path.basename(path), foreground=FG)
        self.log(f"Image sélectionnée : {path}")

    def on_analyze_image(self):
        if not self.image_path:
            self.log("⚠️  Choisis d'abord une image.")
            return
        try:
            max_dim = float(self.max_dim_var.get())
        except ValueError:
            self.log("⚠️  Résolution d'analyse invalide.")
            return
        try:
            detail_level = float(self.detail_var.get())
        except ValueError:
            self.log("⚠️  Niveau de détail invalide.")
            return

        # Le "niveau de détail" (1 à 10, plus intuitif dans l'UI) est
        # converti vers epsilon_factor (échelle inverse et beaucoup
        # plus fine, utilisée en interne par cv2.approxPolyDP).
        epsilon_factor = max(0.0002, detail_level * 0.0004)

        self.log("Analyse de l'image...")
        try:
            paths = image_to_lines(self.image_path, max_dimension=max_dim,
                                    epsilon_factor=epsilon_factor)
        except Exception as e:
            self.log(f"⛔ Erreur d'analyse : {e}")
            return

        if not paths:
            self.log("⚠️  Aucun contour détecté.")
            return

        self.current_paths = paths
        self.current_source = "image"
        self.log(f"✅ {len(paths)} tracés détectés.")
        self._render_preview(paths)
        self.preview_info.configure(
            text=f"Aperçu : image — {len(paths)} tracés détectés.")
        self._update_estimate()

    # ------------------------------------------------------------ #
    # Callbacks : Texte
    # ------------------------------------------------------------ #
    def on_generate_text(self):
        text = self.text_var.get().strip()
        if not text:
            self.log("⚠️  Saisis d'abord un texte.")
            return
        try:
            font_size = float(self.font_size_var.get())
        except ValueError:
            self.log("⚠️  Taille de police invalide.")
            return

        self.log(f"Génération du texte « {text} »...")
        try:
            paths = text_to_lines(text, font_size=int(font_size))
        except Exception as e:
            self.log(f"⛔ Erreur de génération : {e}")
            return

        self.current_paths = paths
        self.current_source = "texte"
        self.log(f"✅ {len(paths)} tracés générés.")
        self._render_preview(paths)
        self.preview_info.configure(
            text=f"Aperçu : texte — {len(paths)} tracés générés.")
        self._update_estimate()

    # ------------------------------------------------------------ #
    # Callbacks : Recherche d'images en ligne
    # ------------------------------------------------------------ #
    def on_search_images(self):
        query = self.search_query_var.get().strip()
        if not query:
            self.log("⚠️  Saisis d'abord un terme de recherche.")
            return

        try:
            max_results = max(1, min(30, int(float(self.search_count_var.get()))))
        except ValueError:
            self.log("⚠️  Nombre de résultats invalide.")
            return

        if not image_search.is_available():
            self.log("⛔ Recherche indisponible : installe d'abord le "
                      "paquet requis (pip install ddgs requests pillow).")
            self.search_status_label.configure(
                text="Recherche indisponible (dépendance manquante).",
                foreground=DANGER)
            return

        self.search_button.configure(state="disabled")
        self.search_status_label.configure(
            text=f"Recherche en cours pour « {query} »...", foreground=FG_MUTED)
        self.log(f"Recherche d'images en ligne : « {query} »...")
        self._clear_search_results()

        threading.Thread(target=self._search_worker, args=(query, max_results),
                          daemon=True).start()

    def _search_worker(self, query, max_results):
        try:
            results = image_search.search_images_online(
                query, max_results=max_results)
        except Exception as e:
            self.root.after(0, lambda: self._on_search_error(str(e)))
            return

        # Télécharge les miniatures ici (thread de fond, réseau),
        # les objets Tkinter PhotoImage seront eux créés plus tard
        # sur le thread principal (obligatoire avec Tkinter).
        for r in results:
            try:
                r["thumb_bytes"] = image_search.fetch_bytes(r["thumbnail_url"])
            except Exception:
                r["thumb_bytes"] = None

        self.root.after(0, lambda: self._on_search_success(results))

    def _on_search_error(self, message):
        self.search_button.configure(state="normal")
        self.search_status_label.configure(
            text=f"⛔ {message}", foreground=DANGER)
        self.log(f"⛔ Recherche échouée : {message}")

    def _on_search_success(self, results):
        self.search_button.configure(state="normal")
        self.search_results = results
        usable = [r for r in results if r.get("thumb_bytes")]

        if not usable:
            self.search_status_label.configure(
                text="Aucun résultat exploitable.", foreground=WARN)
            self.log("⚠️  Aucun résultat exploitable pour cette recherche.")
            return

        self.search_status_label.configure(
            text=f"{len(usable)} résultat(s) — clique sur une image pour "
                 f"l'utiliser.", foreground=OK)
        self.log(f"✅ {len(usable)} résultat(s) trouvé(s).")
        self._display_search_results(usable)

    def _clear_search_results(self):
        for child in self.search_results_frame.winfo_children():
            child.destroy()
        self.search_thumb_refs.clear()

    def _display_search_results(self, results):
        self._clear_search_results()

        columns = 3
        thumb_w, thumb_h = 150, 110

        for i, result in enumerate(results):
            try:
                img = Image.open(io.BytesIO(result["thumb_bytes"]))
                img.thumbnail((thumb_w, thumb_h))
                photo = ImageTk.PhotoImage(img)
            except Exception:
                continue

            self.search_thumb_refs.append(photo)  # évite le garbage collection

            card = tk.Frame(self.search_results_frame, bg=BG_PANEL,
                             highlightbackground="#3a3a3a", highlightthickness=1)
            card.grid(row=i // columns, column=i % columns,
                      padx=6, pady=6, sticky="nsew")
            self.search_results_frame.grid_columnconfigure(i % columns, weight=1)

            thumb_btn = tk.Label(card, image=photo, bg=BG_PANEL, cursor="hand2")
            thumb_btn.pack(padx=6, pady=(6, 2))

            title = (result.get("title") or "").strip() or "(sans titre)"
            if len(title) > 40:
                title = title[:37] + "..."
            ttk.Label(card, text=title, style="Panel.TLabel",
                      wraplength=thumb_w).pack(padx=6)

            source = result.get("source") or ""
            if source:
                ttk.Label(card, text=source, style="Muted.TLabel",
                          wraplength=thumb_w).pack(padx=6, pady=(0, 4))

            use_btn = ttk.Button(card, text="Utiliser cette image",
                                  style="Secondary.TButton",
                                  command=lambda r=result: self.on_select_search_result(r))
            use_btn.pack(fill="x", padx=6, pady=(0, 6))
            thumb_btn.bind("<Button-1>",
                            lambda e, r=result: self.on_select_search_result(r))

    def on_select_search_result(self, result):
        """
        Demande une confirmation explicite avant de télécharger et
        d'utiliser une image trouvée en ligne : l'utilisateur doit
        valider consciemment qu'il a le droit d'utiliser cette image
        (droits d'auteur / licence) avant qu'elle ne remplace l'image
        courante.
        """
        title = result.get("title") or "(sans titre)"
        source = result.get("source") or "source inconnue"

        confirmed = messagebox.askyesno(
            "Confirmer l'utilisation de cette image",
            f"Image : {title}\n"
            f"Source : {source}\n\n"
            f"Cette image provient d'une recherche en ligne. "
            f"Vérifie que tu as le droit de l'utiliser (droits "
            f"d'auteur / licence) avant de continuer.\n\n"
            f"Télécharger et utiliser cette image pour le dessin ?"
        )
        if not confirmed:
            self.log("Sélection annulée par l'utilisateur.")
            return

        self.log(f"Téléchargement de l'image sélectionnée : « {title} »...")
        threading.Thread(target=self._download_worker, args=(result,),
                          daemon=True).start()

    def _download_worker(self, result):
        try:
            if self._search_temp_dir is None:
                self._search_temp_dir = tempfile.mkdtemp(prefix="dotaris_search_")

            ext = ".jpg"
            url = result.get("image_url") or ""
            for candidate in (".png", ".jpg", ".jpeg", ".bmp", ".webp"):
                if candidate in url.lower():
                    ext = candidate
                    break

            dest_path = os.path.join(
                self._search_temp_dir, f"image_{len(os.listdir(self._search_temp_dir))}{ext}"
            )
            image_search.download_image(result["image_url"], dest_path)
        except Exception as e:
            self.root.after(0, lambda: self.log(f"⛔ Téléchargement échoué : {e}"))
            return

        self.root.after(0, lambda: self._on_download_success(dest_path))

    def _on_download_success(self, dest_path):
        self.image_path = dest_path
        self.image_label.configure(text=os.path.basename(dest_path), foreground=FG)
        self.log(f"✅ Image téléchargée et prête à analyser : {dest_path}")
        self.notebook.select(0)  # bascule vers l'onglet "Image"

    # ------------------------------------------------------------ #
    # Callbacks : Calibration (2 points)
    # ------------------------------------------------------------ #
    def on_calibrate(self):
        if self.draw_thread and self.draw_thread.is_alive():
            return
        self.calib_button.configure(state="disabled")
        self.calib_step = 1
        self.zone_p1 = None
        self.zone_p2 = None
        threading.Thread(target=self._calibrate_worker, daemon=True).start()

    def _calibrate_worker(self):
        self.log("Calibration — coin SUPÉRIEUR-GAUCHE dans 3 secondes... "
                  "positionne la souris.")
        for i in (3, 2, 1):
            self.log(f"  {i}...")
            threading.Event().wait(1)
        x, y = get_mouse_position()
        self.zone_p1 = (x, y)
        self.log(f"✅ Coin supérieur-gauche : ({x}, {y})")

        self.log("Calibration — coin INFÉRIEUR-DROIT dans 3 secondes... "
                  "positionne la souris.")
        for i in (3, 2, 1):
            self.log(f"  {i}...")
            threading.Event().wait(1)
        x2, y2 = get_mouse_position()
        self.zone_p2 = (x2, y2)
        self.log(f"✅ Coin inférieur-droit : ({x2}, {y2})")

        zone_w, zone_h = self._current_zone_size()
        self.root.after(0, lambda: self.zone_label.configure(
            text=f"Zone calibrée : {zone_w}x{zone_h}px "
                 f"(de {self.zone_p1} à {self.zone_p2})",
            foreground=OK))
        self.root.after(0, lambda: self.calib_button.configure(state="normal"))
        self.root.after(0, self._update_estimate)

    # ------------------------------------------------------------ #
    # Callbacks : Start / Pause / Stop
    # ------------------------------------------------------------ #
    def on_start(self):
        if self.draw_thread and self.draw_thread.is_alive():
            return

        if not self.current_paths:
            self.log("⚠️  Analyse une image ou génère un texte avant de "
                      "lancer le dessin.")
            return
        if self.zone_p1 is None or self.zone_p2 is None:
            self.log("⚠️  Calibre d'abord la zone de dessin (2 coins).")
            return

        try:
            spacing = max(1, float(self.spacing_var.get()))
        except ValueError:
            self.log("⚠️  Écartement des points invalide.")
            return

        try:
            threshold_min = float(self.confirm_threshold_var.get())
        except ValueError:
            threshold_min = 15

        scale = self._compute_scale()
        speed = self._speed_presets()[self.speed_var.get()]
        image_space_spacing = spacing / scale if scale else spacing
        estimated = estimate_draw_time(
            self.current_paths, scale=scale,
            point_spacing=image_space_spacing, countdown=3, **speed
        )

        if estimated > threshold_min * 60:
            minutes, seconds = divmod(int(estimated), 60)
            confirmed = messagebox.askyesno(
                "Dessin long — confirmer ?",
                f"Ce dessin va prendre environ {minutes} min {seconds:02d} s, "
                f"ce qui dépasse le seuil configuré ({threshold_min:.0f} min).\n\n"
                f"Continuer quand même ?"
            )
            if not confirmed:
                self.log("Lancement annulé (durée estimée trop longue).")
                return

        self.stop_event.clear()
        self.pause_event.clear()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.pause_button.configure(state="normal", text="⏸  Pause")

        self.draw_thread = threading.Thread(
            target=self._draw_worker, args=(spacing,), daemon=True
        )
        self.draw_thread.start()

    def _draw_worker(self, point_spacing):
        try:
            paths = self.current_paths
            if self.optimize_order_var.get():
                self.log("Optimisation de l'ordre des tracés...")
                paths = order_paths_greedy(paths)

            scale = self._compute_scale()
            self.log(f"Échelle calculée pour remplir la zone : {scale:.3f}")

            image_space_spacing = point_spacing / scale if scale else point_spacing

            speed = self._speed_presets()[self.speed_var.get()]

            zone_x1, zone_y1 = self.zone_p1

            draw(
                paths,
                zone_x1,
                zone_y1,
                scale=scale,
                countdown=3,
                stop_event=self.stop_event,
                pause_event=self.pause_event,
                log=self.log,
                point_spacing=image_space_spacing,
                **speed,
            )
        except Exception as e:
            self.log(f"⛔ Erreur : {e}")
        finally:
            self.root.after(0, self._on_draw_finished)

    def _on_draw_finished(self):
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self.pause_button.configure(state="disabled", text="⏸  Pause")

    def on_toggle_pause(self):
        if not (self.draw_thread and self.draw_thread.is_alive()):
            return
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_button.configure(text="⏸  Pause")
            self.log("▶️  Reprise demandée...")
        else:
            self.pause_event.set()
            self.pause_button.configure(text="▶  Reprendre")
            self.log("Pause demandée...")

    def on_stop(self):
        self.stop_event.set()
        self.pause_event.clear()
        self.log("Arrêt demandé...")


def main():
    root = tk.Tk()
    DotarisGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()