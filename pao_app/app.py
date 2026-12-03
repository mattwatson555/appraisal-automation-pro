"""
Appraisal Automation Professional — AAP
"""
import csv, json, os, re, sys, threading, time, subprocess, tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from datetime import datetime

import customtkinter as ctk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from duval_pao import get_property, search_address, search_owner, get_adapter
from duval_pao.counties import (
    county_display_names, default_county, get_county_by_display_name,
)
from duval_pao.adapters.base import SearchNotSupported
from duval_pao.models.property import PropertyRecord
from duval_pao.mismo_export import save_mismo_xml
from duval_pao.rpti_export import save_rpti
from duval_pao.zillow import fetch_zillow
from duval_pao.fema import fetch_flood_data, geocode_address
from duval_pao.uad_mapping import format_count, site_area_sqft

# ── Apple light theme ────────────────────────────────────────────────────── #
ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

BG        = "#F2F2F7"   # iOS system grouped background
SIDEBAR   = "#F2F2F7"
SURFACE   = "#FFFFFF"
SURFACE2  = "#F9F9FB"
SEG_BG    = "#E5E5EA"   # segmented control track
BORDER    = "#D1D1D6"
BORDER2   = "#E5E5EA"
ACCENT    = "#007AFF"   # Apple blue
ACCENTHV  = "#0066DD"
GREEN     = "#34C759"   # Apple green
GREENHV   = "#28A745"
TEXT      = "#1C1C1E"
TEXT2     = "#3C3C43"
MUTED     = "#8E8E93"
SEL_ROW   = "#EBF3FF"
DANGER    = "#FF3B30"
SUCCESS   = "#34C759"

SF = "SF Pro Display" if sys.platform == "darwin" else "-apple-system"
FONT = FONT_SM = FONT_MD = FONT_LG = FONT_XL = FONT_MONO = None

STREET_TYPES = ["","Alley","Avenue","Boulevard","Circle","Court","Cove","Creek",
    "Drive","Expressway","Highway","Lane","Loop","Park","Parkway","Place",
    "Road","Run","Street","Terrace","Trail","Way"]
CITIES = ["","Jacksonville","Jacksonville Beach","Atlantic Beach",
          "Neptune Beach","Baldwin","Ponte Vedra"]


def _is_empty_record(rec) -> bool:
    """A parser that hit a 'no results' page returns an all-blank record."""
    v = rec.values
    return not any([
        (rec.owner_name or "").strip(), (rec.site_address or "").strip(),
        (rec.mailing_address or "").strip(), rec.buildings, rec.sales_history,
        (v.just_value_certified or "").strip() if v else "",
    ])


def _safe_filename_part(s: str) -> str:
    """Parcel IDs can contain / : spaces etc. — illegal in Windows filenames."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s or "").strip("_") or "parcel"


def flat(rec):
    v,b,l = rec.values,(rec.buildings[0] if rec.buildings else None),(rec.land_records[0] if rec.land_records else None)
    return {"RE Number":rec.re_number,"Owner":rec.owner_name,"Mailing Address":rec.mailing_address,
            "Mailing CSZ":rec.mailing_city_state_zip,"Site Address":rec.site_address,
            "Site CSZ":rec.site_city_state_zip,"Tax District":rec.tax_district,
            "Property Use":f"{rec.property_use_code} {rec.property_use_desc}",
            "Subdivision":rec.subdivision_name,"Total Area":rec.total_area,
            "Just Value":v.just_value_certified,"Assessed Value":v.assessed_value_certified,
            "Taxable Value":v.taxable_value_certified,"Building Value":v.total_building_value_certified,
            "Land Value":v.land_value_market_certified,
            "Year Built":b.year_built if b else "","Building Type":b.building_type if b else "",
            "Beds":b.bedrooms if b else "","Baths":b.baths if b else "",
            "Gross Area":b.gross_area if b else "","Heated Area":b.heated_area if b else "",
            "Land Use":l.use_description if l else "","Zoning":l.zoning if l else "",
            "Legal Desc":" | ".join(rec.legal_description),
            "Last Sale Date":rec.sales_history[0].sale_date if rec.sales_history else "",
            "Last Sale Price":rec.sales_history[0].sale_price if rec.sales_history else "",
            "Source URL":rec.source_url,"Fetched":rec.fetch_timestamp}


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Appraisal Automation Professional")
        self.geometry("1200x900")
        self.minsize(1000, 780)
        self.configure(fg_color=BG)
        global FONT, FONT_SM, FONT_MD, FONT_LG, FONT_XL, FONT_MONO
        FONT      = ctk.CTkFont(family="Helvetica Neue", size=13)
        FONT_SM   = ctk.CTkFont(family="Helvetica Neue", size=11)
        FONT_MD   = ctk.CTkFont(family="Helvetica Neue", size=13, weight="bold")
        FONT_LG   = ctk.CTkFont(family="Helvetica Neue", size=15, weight="bold")
        FONT_XL   = ctk.CTkFont(family="Helvetica Neue", size=17, weight="bold")
        FONT_MONO = ctk.CTkFont(family="Menlo", size=12)
        self._results: list[PropertyRecord] = []
        self._selected: PropertyRecord | None = None
        self._start_t = 0.0
        self._timer_job = None
        self._busy = False
        self._search_mode = tk.StringVar(value="Parcel")
        self._build()

    # ── Build ──────────────────────────────────────────────────────────── #
    def _build(self):
        # Title bar
        tbar = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=0, height=52,
                             border_width=0)
        tbar.pack(fill="x", side="top")
        tbar.pack_propagate(False)

        # Traffic light dots (decorative on Windows)
        dot_frame = ctk.CTkFrame(tbar, fg_color="transparent")
        dot_frame.pack(side="left", padx=14, pady=16)
        for color in ["#FF5F57","#FEBC2E","#28C840"]:
            d = tk.Canvas(dot_frame, width=13, height=13,
                          bg=SURFACE, highlightthickness=0)
            d.create_oval(1,1,12,12, fill=color, outline="")
            d.pack(side="left", padx=3)

        ctk.CTkLabel(tbar, text="Appraisal Automation Professional", font=FONT_XL,
                     text_color=TEXT).pack(side="left", padx=(12,0))

        # County picker (right side of titlebar)
        _default_cfg = default_county()
        self._active_county = _default_cfg          # CountyConfig of the active county
        self._county_var = ctk.StringVar(value=_default_cfg.display_name)
        ctk.CTkLabel(tbar, text="County", font=FONT_SM,
                     text_color=MUTED).pack(side="right", padx=(0,4), pady=16)
        ctk.CTkOptionMenu(tbar, values=county_display_names(),
                          variable=self._county_var, width=200, height=32,
                          command=self._on_county_change,
                          fg_color=SURFACE2, button_color=BORDER,
                          button_hover_color=BORDER2,
                          dropdown_fg_color=SURFACE,
                          text_color=TEXT, font=FONT,
                          corner_radius=8).pack(side="right", padx=(0,16), pady=10)

        # Thin progress line
        self._prog_canvas = tk.Canvas(self, height=3, bg=BG, highlightthickness=0)
        self._prog_canvas.pack(fill="x")
        self._prog_line = None

        # Separator
        sep = ctk.CTkFrame(self, fg_color=BORDER2, height=1)
        sep.pack(fill="x")

        # Body
        body = ctk.CTkFrame(self, fg_color=BG)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=0, minsize=264)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(body, fg_color=SIDEBAR, corner_radius=0,
                                border_width=0, width=264)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)

        sep2 = ctk.CTkFrame(body, fg_color=BORDER, width=1)
        sep2.grid(row=0, column=0, sticky="nse")

        main = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")

        self._build_sidebar(sidebar)
        self._build_main(main)

        # Status bar
        sbar = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=0, height=28)
        sbar.pack(fill="x", side="bottom")
        sep3 = ctk.CTkFrame(sbar, fg_color=BORDER2, height=1)
        sep3.pack(fill="x", side="top")
        self._status_var = ctk.StringVar(value="Ready")
        self._status_lbl = ctk.CTkLabel(sbar, textvariable=self._status_var,
                                         text_color=MUTED, font=FONT_SM)
        self._status_lbl.pack(side="left", padx=16, pady=5)
        self._elapsed_lbl = ctk.CTkLabel(sbar, text="", text_color=ACCENT, font=FONT_SM)
        self._elapsed_lbl.pack(side="right", padx=16)

    # ── Sidebar ────────────────────────────────────────────────────────── #
    def _build_sidebar(self, p):
        inner = ctk.CTkScrollableFrame(p, fg_color="transparent",
                                        scrollbar_button_color=BG,
                                        scrollbar_button_hover_color=BORDER)
        inner.pack(fill="both", expand=True, padx=0, pady=0)
        inner.columnconfigure(0, weight=1)

        # Section label
        ctk.CTkLabel(inner, text="SEARCH", font=ctk.CTkFont(family="Helvetica Neue",
                     size=11, weight="bold"), text_color=MUTED
                     ).pack(anchor="w", padx=16, pady=(20,8))

        # Segmented control (custom)
        seg_outer = ctk.CTkFrame(inner, fg_color=SEG_BG, corner_radius=9, height=34)
        seg_outer.pack(fill="x", padx=12, pady=(0,16))
        seg_outer.pack_propagate(False)

        self._seg_btns = {}
        seg_inner = ctk.CTkFrame(seg_outer, fg_color="transparent")
        seg_inner.pack(fill="both", expand=True, padx=3, pady=3)
        seg_inner.columnconfigure((0,1,2), weight=1)
        for i, mode in enumerate(["Parcel","Address","Owner"]):
            b = ctk.CTkButton(seg_inner, text=mode,
                              fg_color=SURFACE if mode=="Parcel" else "transparent",
                              text_color=TEXT if mode=="Parcel" else MUTED,
                              hover_color=BORDER2 if mode!="Parcel" else SURFACE,
                              height=28, corner_radius=7, width=0,
                              font=ctk.CTkFont(family="Helvetica Neue",size=11,weight="bold"),
                              command=lambda m=mode: self._switch_mode(m))
            b.grid(row=0, column=i, sticky="nsew", padx=1)
            self._seg_btns[mode] = b

        # Search fields container
        self._fields_frame = ctk.CTkFrame(inner, fg_color="transparent")
        self._fields_frame.pack(fill="x", padx=0)
        self._build_parcel_fields(self._fields_frame)

        # Search button
        self._search_btn = ctk.CTkButton(
            inner, text="Search", height=40, corner_radius=10,
            fg_color=ACCENT, hover_color=ACCENTHV, text_color="white",
            font=ctk.CTkFont(family="Helvetica Neue", size=14, weight="bold"),
            command=self._run_search)
        self._search_btn.pack(fill="x", padx=12, pady=(8,4))
        self._search_btn.bind("<Return>", lambda e: self._run_search())

    def _switch_mode(self, mode):
        self._search_mode.set(mode)
        for m, b in self._seg_btns.items():
            if m == mode:
                b.configure(fg_color=SURFACE, text_color=TEXT)
            else:
                b.configure(fg_color="transparent", text_color=MUTED)
        for w in self._fields_frame.winfo_children():
            w.destroy()
        if mode == "Parcel":
            self._build_parcel_fields(self._fields_frame)
        elif mode == "Address":
            self._build_addr_fields(self._fields_frame)
        else:
            self._build_owner_fields(self._fields_frame)

    def _label(self, p, text):
        ctk.CTkLabel(p, text=text.upper(),
                     font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
                     text_color=MUTED).pack(anchor="w", padx=16, pady=(10,3))

    def _input(self, p, placeholder="", height=38):
        e = ctk.CTkEntry(p, placeholder_text=placeholder,
                         fg_color=SURFACE, border_color=BORDER,
                         text_color=TEXT, placeholder_text_color=MUTED,
                         font=FONT, height=height, corner_radius=10,
                         border_width=1)
        e.pack(fill="x", padx=12, pady=(0,2))
        e.bind("<Return>", lambda ev: self._run_search())
        return e

    def _dropdown(self, p, values):
        m = ctk.CTkOptionMenu(p, values=values, fg_color=SURFACE,
                              button_color=BORDER, button_hover_color=BORDER2,
                              dropdown_fg_color=SURFACE, text_color=TEXT,
                              font=FONT, height=36, corner_radius=10)
        m.pack(fill="x", padx=12, pady=(0,2))
        m.set(values[0])
        return m

    def _build_parcel_fields(self, p):
        self._label(p, "RE# / Parcel ID")
        self._pe = self._input(p, "e.g. 023364-0000", height=42)
        ctk.CTkLabel(p, text="Dashes are optional", font=FONT_SM,
                     text_color=MUTED).pack(anchor="w", padx=16, pady=(2,0))

    def _build_addr_fields(self, p):
        self._label(p, "Street Number")
        self._anum = self._input(p, "937")
        self._label(p, "Street Name")
        self._aname = self._input(p, "Ethan Allen")
        self._label(p, "Street Type")
        self._atype = self._dropdown(p, STREET_TYPES)
        self._label(p, "City")
        self._acity = self._dropdown(p, CITIES)

    def _build_owner_fields(self, p):
        self._label(p, "Owner Name")
        self._oe = self._input(p, "Last name or Last First")
        ctk.CTkLabel(p, text="Last name only = more results",
                     font=FONT_SM, text_color=MUTED).pack(anchor="w", padx=16, pady=(2,0))

    # ── Main panel ─────────────────────────────────────────────────────── #
    def _build_main(self, p):
        # Top bar
        top = ctk.CTkFrame(p, fg_color=SURFACE, height=54, corner_radius=0)
        top.pack(fill="x")
        top.pack_propagate(False)

        ctk.CTkLabel(top, text="Results", font=FONT_XL,
                     text_color=TEXT).pack(side="left", padx=20, pady=15)
        self._count_lbl = ctk.CTkLabel(top, text="", font=FONT_SM,
                                        text_color=MUTED)
        self._count_lbl.pack(side="left", padx=(0,0), pady=15)

        # Action buttons
        self._send_btn = ctk.CTkButton(
            top, text="  Send to Appraisal Report",
            width=200, height=34, corner_radius=8,
            fg_color=GREEN, hover_color=GREENHV, text_color="white",
            font=FONT_MD, command=self._send_to_aip, state="disabled")
        self._send_btn.pack(side="right", padx=(6,20), pady=10)

        ctk.CTkButton(top, text="Export CSV", width=96, height=34, corner_radius=8,
                      fg_color=SURFACE2, hover_color=BG, text_color=TEXT2,
                      border_color=BORDER, border_width=1,
                      font=FONT, command=self._export_csv
                      ).pack(side="right", padx=(0,4), pady=10)
        ctk.CTkButton(top, text="Export JSON", width=96, height=34, corner_radius=8,
                      fg_color=SURFACE2, hover_color=BG, text_color=TEXT2,
                      border_color=BORDER, border_width=1,
                      font=FONT, command=self._export_json
                      ).pack(side="right", padx=(0,4), pady=10)
        ctk.CTkButton(top, text="Clear", width=56, height=34, corner_radius=8,
                      fg_color=SURFACE2, hover_color=BG, text_color=MUTED,
                      border_color=BORDER, border_width=1,
                      font=FONT, command=self._clear
                      ).pack(side="right", padx=(0,4), pady=10)

        sep = ctk.CTkFrame(p, fg_color=BORDER2, height=1)
        sep.pack(fill="x")

        # Table column header
        hdr = ctk.CTkFrame(p, fg_color=SURFACE2, corner_radius=0, height=30)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        cols_conf = [
            ("RE#",        108, "w"),
            ("Owner",      190, "w"),
            ("Address",    170, "w"),
            ("Just Value", 108, "e"),
            ("Assessed",   108, "e"),
            ("Beds",        46, "center"),
            ("Built",       68, "center"),
        ]
        for (label, width, anchor) in cols_conf:
            ctk.CTkLabel(hdr, text=label.upper(),
                         font=ctk.CTkFont(family="Helvetica Neue",size=10,weight="bold"),
                         text_color=MUTED, width=width, anchor=anchor
                         ).pack(side="left", padx=(6,0), pady=0)

        sep2 = ctk.CTkFrame(p, fg_color=BORDER2, height=1)
        sep2.pack(fill="x")

        # Treeview
        tf = ctk.CTkFrame(p, fg_color=SURFACE, corner_radius=0)
        tf.pack(fill="both", expand=True)

        sty = ttk.Style()
        sty.theme_use("clam")
        sty.configure("Apple.Treeview",
            background=SURFACE, foreground=TEXT,
            fieldbackground=SURFACE, borderwidth=0,
            rowheight=36, font=("Helvetica Neue", 13))
        sty.configure("Apple.Treeview.Heading",
            background=SURFACE2, foreground=MUTED,
            borderwidth=0, relief="flat",
            font=("Helvetica Neue", 10, "bold"))
        sty.map("Apple.Treeview",
            background=[("selected", SEL_ROW)],
            foreground=[("selected", TEXT)])
        sty.layout("Apple.Treeview", [
            ("Treeview.treearea", {"sticky": "nswe"})])

        cols = ("re","owner","addr","just","assessed","beds","built")
        self._tree = ttk.Treeview(tf, columns=cols, show="headings",
                                   style="Apple.Treeview", selectmode="browse")
        ws = {"re":108,"owner":190,"addr":170,"just":108,"assessed":108,"beds":46,"built":68}
        for c in cols:
            self._tree.heading(c, text="")
            self._tree.column(c, width=ws[c], anchor="w", stretch=c=="owner")

        vsb = ttk.Scrollbar(tf, orient="vertical", command=self._tree.yview)
        sty.configure("Vertical.TScrollbar",
            background=SURFACE2, troughcolor=SURFACE2,
            arrowcolor=MUTED, borderwidth=0, relief="flat")

        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._tree.bind("<<TreeviewSelect>>", self._on_select)
        self._tree.bind("<Double-1>", self._on_select)
        self._tree.tag_configure("even", background=SURFACE)
        self._tree.tag_configure("odd",  background=SURFACE2)
        self._tree.tag_configure("sel",  background=SEL_ROW)

        # Detail panel (cards + full text)
        sep3 = ctk.CTkFrame(p, fg_color=BORDER2, height=1)
        sep3.pack(fill="x")
        self._detail_area = ctk.CTkFrame(p, fg_color=SURFACE2, corner_radius=0)
        self._detail_area.pack(fill="x")
        self._build_detail_empty()

    def _build_detail_empty(self):
        for w in self._detail_area.winfo_children():
            w.destroy()
        ctk.CTkLabel(self._detail_area, text="Select a property to view details",
                     text_color=MUTED, font=FONT).pack(expand=True)

    def _build_detail_cards(self, rec: PropertyRecord):
        for w in self._detail_area.winfo_children():
            w.destroy()
        v = rec.values
        b = rec.buildings[0] if rec.buildings else None
        l = rec.land_records[0] if rec.land_records else None

        # ── Stat cards row ───────────────────────────────────────────── #
        cards_row = ctk.CTkFrame(self._detail_area, fg_color="transparent")
        cards_row.pack(fill="x", padx=10, pady=(10, 6))

        def scard(label, value, col=TEXT):
            f = ctk.CTkFrame(cards_row, fg_color=SURFACE, corner_radius=9,
                              border_color=BORDER2, border_width=1)
            f.pack(side="left", fill="both", expand=True, padx=3)
            ctk.CTkLabel(f, text=label,
                         font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
                         text_color=MUTED).pack(anchor="w", padx=10, pady=(8, 1))
            ctk.CTkLabel(f, text=value or "—",
                         font=ctk.CTkFont(family="Helvetica Neue", size=14, weight="bold"),
                         text_color=col, wraplength=160).pack(anchor="w", padx=10, pady=(0, 8))

        scard("JUST VALUE",   v.just_value_certified or "—", ACCENT)
        scard("ASSESSED",     v.assessed_value_certified or "—")
        scard("TAXABLE",      v.taxable_value_certified or "—")
        scard("YEAR BUILT",   b.year_built if b else "—")
        if b and b.bedrooms and b.baths:
            scard("BEDS / BATHS", b.bedrooms.split(".")[0] + " / " + format_count(b.baths))
        else:
            scard("BEDS / BATHS", "—")
        scard("HEATED SQFT",  (b.heated_area + " sqft") if b and b.heated_area else "—")

        # ── Divider ──────────────────────────────────────────────────── #
        ctk.CTkFrame(self._detail_area, fg_color=BORDER2, height=1).pack(fill="x", padx=10, pady=(0, 6))

        # ── Full detail text (copyable) ──────────────────────────────── #
        txt_outer = ctk.CTkFrame(self._detail_area, fg_color=SURFACE,
                                  corner_radius=10, border_color=BORDER2, border_width=1)
        txt_outer.pack(fill="x", padx=10, pady=(0, 10))

        lines = [
            "RE#: {}    Tax District: {}    Parcel Area: {} sqft".format(
                rec.re_number, rec.tax_district,
                site_area_sqft(rec.total_area, self._active_county.code) or "—"),
            "Owner:    {}".format(rec.owner_name),
            "Mailing:  {}, {}".format(rec.mailing_address, rec.mailing_city_state_zip),
            "Site:     {}, {}".format(rec.site_address, rec.site_city_state_zip),
            "Use:      {} {}    Subdivision: {}".format(
                rec.property_use_code, rec.property_use_desc, rec.subdivision_name),
            "",
            "── Values " + "─" * 60,
            "  Just (Market) Value:  {:>14}    In Progress: {}".format(
                v.just_value_certified, v.just_value_progress),
            "  Assessed Value:       {:>14}    In Progress: {}".format(
                v.assessed_value_certified, v.assessed_value_progress),
            "  Taxable Value:        {:>14}".format(v.taxable_value_certified),
            "  Building Value:       {:>14}    Land Value: {}".format(
                v.total_building_value_certified, v.land_value_market_certified),
        ]
        if b:
            lines += [
                "",
                "── Building " + "─" * 58,
                "  Type: {}    Built: {}    Value: {}".format(
                    b.building_type, b.year_built, b.building_value),
                "  Beds: {}    Baths: {}    Stories: {}".format(
                    b.bedrooms.split(".")[0] if b.bedrooms else "—",
                    format_count(b.baths) if b.baths else "—",
                    b.stories),
                "  Gross: {} sqft    Heated: {} sqft    Effective: {} sqft".format(
                    b.gross_area, b.heated_area, b.effective_area),
                "  Exterior: {}    Roof: {}    Floor: {}".format(
                    b.exterior_wall, b.roofing_cover, b.flooring),
                "  Heating: {} ({})    A/C: {}".format(
                    b.heating_type, b.heating_fuel, b.air_conditioning),
            ]
        if l:
            lines += [
                "",
                "── Land " + "─" * 62,
                "  Use: {}    Zoning: {}".format(l.use_description, l.zoning),
                "  Front: {} ft    Depth: {} ft    Land Value: {}".format(
                    l.front, l.depth, l.land_value),
            ]
        if rec.legal_description:
            lines += ["", "── Legal Description " + "─" * 50]
            for line in rec.legal_description:
                lines.append("  " + line)
        if rec.extra_features:
            lines += ["", "── Extra Features " + "─" * 52]
            for feat in rec.extra_features:
                lines.append("  {:<8} {:<28} Value: {}".format(
                    feat.feature_code, feat.description, feat.value))
        if rec.sales_history:
            lines += ["", "── Sales History " + "─" * 53]
            for s in rec.sales_history:
                lines.append("  {:<14} {:<14} {:<32} {}".format(
                    s.sale_date, s.sale_price, s.deed_type, s.qualified))

        detail_txt = ctk.CTkTextbox(
            txt_outer, height=260,
            fg_color=SURFACE, text_color=TEXT2,
            font=ctk.CTkFont(family="Courier New", size=12),
            wrap="none", activate_scrollbars=True, border_width=0)
        detail_txt.pack(fill="x", padx=10, pady=10)
        detail_txt.insert("0.0", "\n".join(lines))
        # Leave state normal so user can select text and Ctrl+C to copy


    # ── County selection ──────────────────────────────────────────────── #
    def _adapter(self):
        """Live adapter for the currently selected county."""
        return get_adapter(self._active_county.code)

    def _on_county_change(self, display_name: str):
        try:
            self._active_county = get_county_by_display_name(display_name)
        except KeyError:
            return
        # Reflect search-mode capability for the new county and clear stale results.
        self._clear(silent=True)
        self._set_status(f"County set to {display_name}")

    # ── Search ─────────────────────────────────────────────────────────── #
    def _run_search(self):
        if self._busy: return
        mode = self._search_mode.get()
        self._clear(silent=True)
        self._start_prog()

        if mode == "Parcel":
            q = self._pe.get().strip()
            if not q:
                self._stop_prog("Enter a parcel / RE number.", error=True); return
            threading.Thread(target=self._t_parcel, args=(q,), daemon=True).start()
        elif mode == "Address":
            threading.Thread(target=self._t_address, daemon=True).start()
        else:
            q = self._oe.get().strip()
            if not q:
                self._stop_prog("Enter an owner name.", error=True); return
            threading.Thread(target=self._t_owner, args=(q,), daemon=True).start()

    def _t_parcel(self, re_num):
        try:
            self.after(0, self._set_status, f"Fetching {re_num}…")
            rec = self._adapter().get_by_parcel(re_num)
            if _is_empty_record(rec):
                self.after(0, self._stop_prog,
                           f"No property found for {re_num} in "
                           f"{self._active_county.display_name}.", True)
                return
            elapsed = time.time() - self._start_t
            self.after(0, self._add, [rec])
            self.after(0, self._stop_prog, f"Found in {elapsed:.1f}s", False, True)
        except Exception as e:
            self.after(0, self._stop_prog, f"Error: {type(e).__name__}: {e}", True)

    def _t_address(self):
        try:
            self.after(0, self._set_status, "Searching by address…")
            results = self._adapter().search_by_address(
                street_number=self._anum.get().strip(),
                street_name=self._aname.get().strip(),
                street_type=self._atype.get().strip(),
                city=self._acity.get().strip())
            elapsed = time.time() - self._start_t
            self.after(0, self._add, results)
            self.after(0, self._stop_prog, f"Found {len(results)} in {elapsed:.1f}s", False, True)
        except SearchNotSupported as e:
            self.after(0, self._stop_prog, str(e), True)
        except Exception as e:
            self.after(0, self._stop_prog, f"Error: {type(e).__name__}: {e}", True)

    def _t_owner(self, name):
        try:
            self.after(0, self._set_status, f"Searching for '{name}'…")
            results = self._adapter().search_by_owner(name)
            elapsed = time.time() - self._start_t
            self.after(0, self._add, results)
            self.after(0, self._stop_prog, f"Found {len(results)} in {elapsed:.1f}s", False, True)
        except SearchNotSupported as e:
            self.after(0, self._stop_prog, str(e), True)
        except Exception as e:
            self.after(0, self._stop_prog, f"Error: {type(e).__name__}: {e}", True)

    # ── Results ────────────────────────────────────────────────────────── #
    def _add(self, records: list[PropertyRecord]):
        for rec in records:
            self._results.append(rec)
            v = rec.values
            b = rec.buildings[0] if rec.buildings else None
            row_id = str(len(self._results))
            tag = "even" if len(self._results) % 2 == 0 else "odd"
            try:
                self._tree.insert("", "end", iid=row_id, tags=(tag,), values=(
                    rec.re_number,
                    rec.owner_name[:38],
                    rec.site_address,
                    v.just_value_certified,
                    v.assessed_value_certified,
                    b.bedrooms.split(".")[0] if b and b.bedrooms else "",
                    b.year_built if b else ""))
            except Exception as e:
                self._set_status(f"Display error: {e}", error=True)
        n = len(self._results)
        self._count_lbl.configure(
            text=f"  {n} record{'s' if n!=1 else ''}")

    def _clear(self, silent=False):
        self._results.clear()
        self._selected = None
        for i in self._tree.get_children(): self._tree.delete(i)
        self._count_lbl.configure(text="")
        self._send_btn.configure(state="disabled")
        self._build_detail_empty()
        if not silent: self._set_status("Cleared.")

    def _on_select(self, _=None):
        sel = self._tree.selection()
        if not sel:
            return
        try:
            idx = int(sel[0]) - 1
            if idx < 0 or idx >= len(self._results):
                return
            rec = self._results[idx]
        except (ValueError, IndexError, TypeError):
            return
        self._selected = rec
        self._send_btn.configure(state="normal")
        try:
            self._build_detail_cards(rec)
        except Exception as e:
            self._set_status(f"Detail error: {e}", error=True)

    # ── Send to Appraisal Report ─────────────────────────────────────────── #
    def _send_to_aip(self):
        if not self._selected: return
        rec = self._selected

        # ── Step 1: Show progress dialog ────────────────────────────────── #
        prog = ctk.CTkToplevel(self)
        prog.title("Preparing Report")
        prog.geometry("380x160")
        prog.resizable(False, False)
        prog.grab_set()
        prog.lift()
        prog_lbl = ctk.CTkLabel(prog, text="📋  Collecting PAO data...",
                                font=ctk.CTkFont(size=13), anchor="w")
        prog_lbl.pack(padx=24, pady=(28,4), anchor="w")
        prog_sub = ctk.CTkLabel(prog, text="", font=ctk.CTkFont(size=11),
                                text_color=MUTED, anchor="w")
        prog_sub.pack(padx=24, anchor="w")
        prog_bar = ctk.CTkProgressBar(prog, width=330)
        prog_bar.pack(padx=24, pady=16)
        prog_bar.set(0.15)
        prog.update()

        # ── Step 2: Fetch Zillow in background ──────────────────────────── #
        import threading
        zillow_result = [None]

        def _zillow_worker():
            try:
                from duval_pao.zillow import ZillowData
                import re as _re
                address = (rec.site_address or "").strip().strip(",")
                if not address:
                    address = (rec.mailing_address or "").strip().strip(",")
                if not address or len(address) < 5:
                    z = ZillowData(); z.error = "No valid address for Zillow lookup"
                    zillow_result[0] = z; return
                csz = rec.site_city_state_zip or rec.mailing_city_state_zip or ""
                # Strip zip+4 extension (e.g. 32205-5027 → 32205)
                csz = _re.sub(r"(\d{5})-\d{4}", r"\1", csz)
                full_addr = f"{address}, {csz}".strip(", ")
                zillow_result[0] = fetch_zillow(full_addr)
            except Exception as e:
                from duval_pao.zillow import ZillowData
                z = ZillowData(); z.error = str(e)
                zillow_result[0] = z

        prog_lbl.configure(text="🔍  Fetching property reference data...")
        prog_sub.configure(text=rec.site_address or "")
        prog_bar.set(0.35)
        prog.update()

        t = threading.Thread(target=_zillow_worker, daemon=True)
        t.start()
        while t.is_alive():
            self.after(150)
            prog.update()
        t.join()

        zillow = zillow_result[0]
        if zillow and not zillow.error:
            parts = []
            if zillow.zestimate: parts.append(f"Zestimate: {zillow.zestimate}")
            if zillow.bedrooms:  parts.append(f"{zillow.bedrooms}bd/{zillow.bathrooms}ba")
            z_status = "✓ Zillow: " + (", ".join(parts) if parts else "data merged")
        else:
            err = zillow.error if zillow else "unknown"
            z_status = f"⚠ Zillow skipped ({err})"

        # ── Step 2b: Fetch FEMA flood data in background ────────────────── #
        prog_lbl.configure(text="🌊  Fetching FEMA flood zone...")
        prog_sub.configure(text=z_status)
        prog_bar.set(0.55)
        prog.update()

        flood_result = [None]

        def _flood_worker():
            try:
                # Build the full address once — always passed to FEMA so the
                # Census tract lookup runs even when we have Zillow lat/lon.
                addr = (rec.site_address or rec.mailing_address or "").strip(",").strip()
                csz  = rec.site_city_state_zip or rec.mailing_city_state_zip or ""
                import re as _re
                csz = _re.sub(r"(\d{5})-\d{4}", r"\1", csz)
                full_addr = f"{addr}, {csz}".strip(", ")

                lat = lon = None
                if zillow and not zillow.error:
                    if zillow.latitude and zillow.longitude:
                        try:
                            lat = float(zillow.latitude)
                            lon = float(zillow.longitude)
                        except Exception:
                            pass
                flood_result[0] = fetch_flood_data(
                    lat=lat, lon=lon,
                    address=full_addr if len(full_addr) > 5 else None)
            except Exception as e:
                from duval_pao.fema import FloodData
                fd = FloodData(); fd.error = str(e)
                flood_result[0] = fd

        t2 = threading.Thread(target=_flood_worker, daemon=True)
        t2.start()
        while t2.is_alive():
            self.after(150)
            prog.update()
        t2.join()

        flood = flood_result[0]
        if flood and not flood.error and flood.flood_zone:
            f_status = f"✓ FEMA: Zone {flood.flood_zone} (SFHA: {flood.flood_hazard_area})"
        else:
            err = flood.error if flood else "no data"
            f_status = f"⚠ FEMA skipped ({err})"

        # ── Step 3: Build the combined .rpti ────────────────────────────── #
        prog_lbl.configure(text="📄  Building combined report...")
        prog_sub.configure(text=f"{z_status}  |  {f_status}")
        prog_bar.set(0.85)
        prog.update()

        safe_re = _safe_filename_part(rec.re_number.replace("-","_"))
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        rpti_fname = f"PAO_{safe_re}_{ts}.rpti"
        rpti_path  = os.path.join(tempfile.gettempdir(), rpti_fname)
        xml_fname  = f"PAO_{safe_re}_{ts}.xml"
        xml_path   = os.path.join(tempfile.gettempdir(), xml_fname)

        try:
            save_rpti(rec, rpti_path, zillow=zillow, flood=flood,
                      county=self._active_county)
        except Exception as e:
            prog.destroy()
            messagebox.showerror("Export Error", f"Could not generate RPTI:\n{e}"); return
        try:
            save_mismo_xml(rec, xml_path, county=self._active_county)
        except Exception:
            pass

        prog_bar.set(1.0)
        prog_lbl.configure(text="✅  Report ready!")
        prog.update()
        self.after(600, prog.destroy)

        # ── Step 4: Open or save ─────────────────────────────────────────── #
        aip_paths = [
            r"C:\Program Files\SFREP\Appraise-It Pro\AppraiseItPro.exe",
            r"C:\Program Files (x86)\SFREP\Appraise-It Pro\AppraiseItPro.exe",
            r"C:\Program Files\Appraise-It Pro\AppraiseItPro.exe",
        ]
        aip_exe = next((p for p in aip_paths if os.path.exists(p)), None)

        if aip_exe:
            try:
                subprocess.Popen([aip_exe, rpti_path])
                self._set_status(f"Opened in Appraise-It Pro: {rpti_fname}", success=True)
                return
            except Exception: pass

        dest = filedialog.asksaveasfilename(
            defaultextension=".rpti",
            filetypes=[("Appraise-It Pro RPTI","*.rpti"),("All files","*.*")],
            initialfile=rpti_fname,
            title="Save Combined PAO + Zillow Report")
        if dest:
            import shutil; shutil.copy(rpti_path, dest)
            self._set_status(f"Saved: {os.path.basename(dest)}", success=True)
            if zillow and not zillow.error:
                parts = []
                if zillow.zestimate: parts.append(f"Zestimate {zillow.zestimate}")
                if zillow.bedrooms:  parts.append(f"{zillow.bedrooms}bd/{zillow.bathrooms}ba")
                z_note = "\n\n✓ Zillow: " + (", ".join(parts) if parts else "data merged")
            else:
                err = zillow.error if zillow else "unknown"
                z_note = f"\n\n⚠ Zillow skipped: {err}"
            if flood and not flood.error and flood.flood_zone:
                z_note += f"\n✓ FEMA: Zone {flood.flood_zone} (SFHA: {flood.flood_hazard_area})"
            elif flood and flood.error:
                z_note += f"\n⚠ FEMA skipped: {flood.error}"
            messagebox.showinfo("Saved",
                f"Report saved:\n{dest}\n\n"
                f"In Appraise-It Pro: Home tab → Open"
                f"{z_note}")

    # ── Zillow ─────────────────────────────────────────────────────────── #
    def _fetch_zillow(self):
        if not self._selected: return
        rec = self._selected

        # Build the address string for Zillow search
        address = rec.site_address or rec.mailing_address or ""
        if not address:
            messagebox.showerror("No Address", "No site address available for this property.")
            return

        csz = rec.site_city_state_zip or rec.mailing_city_state_zip or ""
        full_address = f"{address}, {csz}".strip(", ")

        self._set_status(f"Fetching Zillow data for {address}...")
        if hasattr(self, "_zillow_btn") and self._zillow_btn: self._zillow_btn.configure(state="disabled", text="Fetching...")
        self.update_idletasks()

        def do_fetch():
            return fetch_zillow(full_address)

        import threading
        result = [None]
        def worker():
            result[0] = do_fetch()
        t = threading.Thread(target=worker, daemon=True)
        t.start()
        # Poll until done
        while t.is_alive():
            self.after(200, lambda: None)
            self.update()
        t.join()

        z = result[0]
        if hasattr(self, "_zillow_btn") and self._zillow_btn: self._zillow_btn.configure(state="normal", text="🔍 Zillow")

        if z.error:
            self._set_status(f"Zillow: {z.error}", error=True)
            messagebox.showerror("Zillow Error", z.error)
            return

        self._show_zillow_panel(z)
        self._set_status(f"Zillow data loaded for {address}", success=True)

    def _show_zillow_panel(self, z):
        """Show Zillow data in a popup window."""
        win = ctk.CTkToplevel(self)
        win.title(f"Zillow Data — {z.address}")
        win.geometry("520x620")
        win.resizable(True, True)
        win.lift()
        win.focus()

        # Header
        hdr = ctk.CTkFrame(win, fg_color="#0074E4", corner_radius=0)
        hdr.pack(fill="x")
        ctk.CTkLabel(hdr, text="🏠 Zillow Reference Data",
                     font=ctk.CTkFont(size=15, weight="bold"),
                     text_color="white").pack(side="left", padx=16, pady=10)
        ctk.CTkLabel(hdr, text="Reference only — does not affect Appraise-It Pro export",
                     font=ctk.CTkFont(size=10), text_color="#cce4ff").pack(side="left")

        # Scrollable content
        scroll = ctk.CTkScrollableFrame(win, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=12, pady=8)

        def row(label, value, highlight=False):
            if not value or value.strip() in ("", "None", "None "):
                return
            f = ctk.CTkFrame(scroll, fg_color="#EBF5FF" if highlight else "transparent",
                             corner_radius=6)
            f.pack(fill="x", pady=2, padx=4)
            ctk.CTkLabel(f, text=label, font=ctk.CTkFont(size=12, weight="bold"),
                         text_color="#555", width=160, anchor="w").pack(side="left", padx=8, pady=4)
            ctk.CTkLabel(f, text=value, font=ctk.CTkFont(size=12),
                         text_color="#111", anchor="w").pack(side="left", padx=4)

        # Values
        row("Zestimate",       z.zestimate, highlight=True)
        if z.zestimate_low and z.zestimate_high:
            row("Zestimate Range", f"{z.zestimate_low} – {z.zestimate_high}")
        row("Rent Zestimate",  z.rent_zestimate)
        row("Annual Taxes",    f"{z.tax_annual_amount} ({z.tax_year})" if z.tax_annual_amount and z.tax_year else z.tax_annual_amount)
        row("Status",          z.listing_status)
        row("List Price",      z.listing_price)
        row("Days on Zillow",  z.days_on_zillow)
        row("Last Sold",       f"{z.last_sold_date}  {z.last_sold_price}")
        row("Bedrooms",        z.bedrooms)
        row("Bathrooms",       z.bathrooms)
        row("Stories",         z.stories)
        row("Living Area",     z.living_area + " sqft" if z.living_area else "")
        row("Lot Size",        z.lot_size)
        row("Year Built",      z.year_built)
        row("Home Type",       z.home_type)
        row("Arch. Style",     z.architectural_style)
        row("Foundation",      ", ".join(z.foundation) if z.foundation else "")
        row("Roof",            z.roof_type)
        row("Heating",         ", ".join(z.heating) if z.heating else "")
        row("Cooling",         ", ".join(z.cooling) if z.cooling else "")
        row("Flooring",        ", ".join(z.flooring) if z.flooring else "")
        row("Appliances",      ", ".join(z.appliances) if z.appliances else "")
        row("Fireplaces",      z.fireplaces_count)
        row("Pool",            ", ".join(z.pool_features) if z.pool_features else "")
        row("Fence",           ", ".join(z.fencing) if z.fencing else "")
        row("Patio/Porch",     ", ".join(z.patio_porch_features) if z.patio_porch_features else "")
        row("Garage Spaces",   z.garage_spaces)
        row("Attached Garage", z.has_attached_garage)
        row("Carport",         z.carport_spaces or z.has_carport)
        row("HOA Fee",         f"{z.hoa_fee} {z.hoa_frequency}".strip() if z.hoa_fee else "")
        row("Coordinates",     f"{z.latitude}, {z.longitude}" if z.latitude else "")
        row("ZPID",            z.zpid)

        # Price history
        if z.price_history:
            ctk.CTkLabel(scroll, text="Price History",
                         font=ctk.CTkFont(size=13, weight="bold"),
                         text_color="#0074E4").pack(anchor="w", padx=12, pady=(10,4))
            for h in z.price_history:
                row(h.get("date",""), f"{h.get('event','')}  {h.get('price','')}")

        # Zillow link
        if z.zillow_url:
            import webbrowser
            link_btn = ctk.CTkButton(win, text="Open on Zillow.com",
                                     fg_color="#0074E4", hover_color="#005BB5",
                                     command=lambda: webbrowser.open(z.zillow_url))
            link_btn.pack(pady=8)

    # ── Export ─────────────────────────────────────────────────────────── #
    def _export_csv(self):
        if not self._results:
            messagebox.showinfo("No data","Run a search first."); return
        path = filedialog.asksaveasfilename(defaultextension=".csv",
            filetypes=[("CSV","*.csv")],
            initialfile=f"pao_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
        if not path: return
        rows = [flat(r) for r in self._results]
        with open(path,"w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)
        self._set_status(f"Exported {len(rows)} rows → {os.path.basename(path)}", success=True)

    def _export_json(self):
        if not self._results:
            messagebox.showinfo("No data","Run a search first."); return
        path = filedialog.asksaveasfilename(defaultextension=".json",
            filetypes=[("JSON","*.json")],
            initialfile=f"pao_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
        if not path: return
        with open(path,"w",encoding="utf-8") as f:
            json.dump([r.to_dict() for r in self._results],f,indent=2,default=str)
        self._set_status(f"Exported → {os.path.basename(path)}", success=True)

    # ── Progress ───────────────────────────────────────────────────────── #
    def _start_prog(self, msg="Searching…"):
        self._busy = True
        self._start_t = time.time()
        self._set_status(msg)
        self._animate_prog(0)

    def _animate_prog(self, pos):
        if not self._busy: return
        w = self._prog_canvas.winfo_width() or 1200
        self._prog_canvas.delete("all")
        bar_w = int(w * 0.35)
        x = int((pos % 1.0) * (w + bar_w)) - bar_w
        self._prog_canvas.create_rectangle(x, 0, x+bar_w, 3, fill=ACCENT, outline="")
        self._timer_job = self.after(16, lambda: self._animate_prog(pos + 0.008))

    def _stop_prog(self, msg="", error=False, success=False):
        self._busy = False
        if self._timer_job:
            self.after_cancel(self._timer_job); self._timer_job = None
        self._prog_canvas.delete("all")
        if not error:
            w = self._prog_canvas.winfo_width() or 1200
            self._prog_canvas.create_rectangle(0,0,w,3,fill=SUCCESS if success else ACCENT,outline="")
            self.after(800, lambda: self._prog_canvas.delete("all"))
        self._elapsed_lbl.configure(text="")
        self._set_status(msg, error=error, success=success)

    def _tick(self):
        if not self._busy: return
        elapsed = time.time() - self._start_t
        self._elapsed_lbl.configure(text=f"{elapsed:.1f}s")
        self._timer_job = self.after(100, self._tick)

    def _set_status(self, msg, error=False, success=False):
        color = DANGER if error else (SUCCESS if success else MUTED)
        self._status_var.set(msg)
        self._status_lbl.configure(text_color=color)


def main():
    App().mainloop()

if __name__ == "__main__":
    main()
