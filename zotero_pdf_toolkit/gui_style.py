"""Shared Tk styles and small, resolution-independent drawing primitives for the desktop UI."""

import tkinter as tk
from tkinter import font, ttk

from PIL import Image, ImageDraw, ImageTk


CANVAS = "#f1f5f9"
PAPER = "#ffffff"
INK = "#172b43"
TEXT = "#32465c"
MUTED = "#546980"
DISABLED = "#8492a4"
EDGE = "#d9e2ec"
RULE = "#e7edf3"
TEAL = "#006c63"
HOVER = "#eaf7f4"
RED = "#b32b36"
AMBER = "#904d09"
BLUE = "#255ca0"


class Appearance:
    """A window owns its fonts and Tk images for their entire lifetime."""

    def __init__(self, root):
        self.root = root
        self.style = style = ttk.Style(root)
        style.theme_use("clam")
        default = font.nametofont("TkDefaultFont", root)
        size = default.actual("size")
        if 0 < size < 10:
            default.configure(size=10)
        family = default.actual("family")
        size = default.actual("size")
        self.regular = default
        self.strong = font.Font(root, family=family, size=size, weight="bold")
        self.heading = font.Font(root, family=family, size=round(size * 1.55), weight="bold")
        self.small = font.Font(root, family=family, size=round(size * .93))
        self.fixed = font.nametofont("TkFixedFont", root).copy()
        self.fixed.configure(size=size)
        if "Consolas" in font.families(root):
            self.fixed.configure(family="Consolas")
        self.scale = max(1, root.winfo_fpixels("1i") / 96, default.metrics("linespace") / 19)
        self.images = {}
        px = self.px
        root.configure(background=CANVAS)
        root.option_add("*TEntry.font", default)
        root.option_add("*TCombobox.font", default)
        root.option_add("*TCombobox*Listbox.background", PAPER)
        root.option_add("*TCombobox*Listbox.foreground", INK)
        root.option_add("*TCombobox*Listbox.selectBackground", TEAL)
        root.option_add("*TCombobox*Listbox.selectForeground", PAPER)
        style.configure(".", font=default, background=PAPER, foreground=TEXT,
                        selectbackground=TEAL, selectforeground=PAPER, focuscolor=TEAL)
        style.configure("Base.TFrame", background=CANVAS)
        style.configure("Rule.TFrame", background=RULE)
        style.configure("TLabel", background=PAPER, foreground=TEXT)
        style.map("TLabel", foreground=[("disabled", DISABLED)])
        style.configure("Hint.TLabel", foreground=MUTED, font=self.small)
        style.configure("Warning.TLabel", foreground=AMBER, background="#fff5df",
                        font=self.small, padding=(px(9), px(4)))
        style.configure("Title.TLabel", foreground=INK, font=self.heading, background=CANVAS)
        style.configure("Heading.TLabel", foreground=INK, font=self.strong, space=px(8))
        style.configure("CPU.TLabel", foreground=MUTED, background=CANVAS)
        for state, fg, bg in (("Ready", TEAL, "#d9f3eb"), ("Busy", BLUE, "#e1ecff"),
                              ("Error", RED, "#ffe4e6"), ("Stopped", AMBER, "#ffefd1")):
            name = state + ".TLabel"
            self._element(state, bg, radius=12)
            style.layout(name, [(state, {"sticky": "nswe", "children": [
                ("Label.padding", {"sticky": "nswe", "children": [("Label.label", {"sticky": "w"})]})
            ]})])
            style.configure(name, foreground=fg, background=CANVAS, font=self.strong,
                            padding=(px(12), px(5)))
        self._element("Card", PAPER, EDGE, radius=10)
        style.layout("Card.TFrame", [("Card", {"sticky": "nswe"})])
        style.configure("Card.TFrame", background=CANVAS)
        self._forms()
        self._buttons()
        self._navigation()
        self._indicators()
        self.logo = self.icon("logo", 38, TEAL)
        root.iconphoto(True, self.logo)

    def px(self, units):
        return round(units * self.scale)

    def _image(self, key, size, draw):
        if key not in self.images:
            side = self.px(size)
            canvas = Image.new("RGBA", (side * 4, side * 4))
            draw(ImageDraw.Draw(canvas), side * 4)
            self.images[key] = ImageTk.PhotoImage(
                canvas.resize((side, side), Image.Resampling.LANCZOS), master=self.root,
            )
        return self.images[key]

    def _element(self, name, fill, border=None, *, radius=6, states=()):
        """Stretch only the center, leaving rounded corners at display resolution."""
        def surface(bg, edge):
            def draw(pen, n):
                pen.rounded_rectangle((0, 0, n-1, n-1), radius=self.px(radius)*4,
                                      fill=bg, outline=edge, width=self.px(1)*4)
            # Tk tiles the center of an image. A very small tile makes
            # repainting large, resizable surfaces slow on Windows.
            side = 112 if name == "Card" else 48
            return self._image((bg, edge, radius, side), side, draw)
        self.style.element_create(name, "image", surface(fill, border),
                                  *((state, surface(bg, edge)) for state, bg, edge in states),
                                  border=self.px(radius + 1), padding=0, width=0, height=0, sticky="nswe")

    def _forms(self):
        s, px = self.style, self.px
        self._element("Field", PAPER, "#c2cfdd", states=[
            ("disabled", "#f4f6f9", "#dfe6ef"), ("focus", PAPER, TEAL), ("active", PAPER, "#739baf"),
        ])
        s.element_create("Picker.downarrow", "image", self.icon("arrow", 23, MUTED),
                         ("disabled", self.icon("arrow", 23, DISABLED)),
                         ("active", self.icon("arrow", 23, TEAL)), sticky="w")
        for name in ("Entry", "Combobox"):
            inside = [(name + ".padding", {"sticky": "nswe", "children": [
                (name + ".textarea", {"sticky": "nswe"}),
            ]})]
            if name == "Combobox":
                inside.insert(0, ("Picker.downarrow", {"side": "right", "sticky": "ns"}))
            style = "T" + name
            s.layout(style, [("Field", {"sticky": "nswe", "children": inside})])
            s.configure(style, padding=(px(10), px(7)), arrowsize=px(16), arrowcolor=MUTED,
                        fieldbackground=PAPER, background=PAPER, borderwidth=0, foreground=INK)
            s.map(style, foreground=[("disabled", DISABLED), ("readonly", INK)],
                  fieldbackground=[("disabled", "#f4f6f9"), ("readonly", PAPER)],
                  selectbackground=[("readonly", PAPER)], selectforeground=[("readonly", INK)],
                  arrowcolor=[("disabled", DISABLED), ("active", TEAL)])
        s.element_create("Tick.indicator", "image", self.icon("box", 20, "#94a6bb"),
                         ("disabled", "selected", self.icon("tick", 20, "#a9b5c3")),
                         ("disabled", self.icon("box", 20, "#cbd5e0")),
                         ("selected", self.icon("tick", 20, TEAL)),
                         ("active", self.icon("box", 20, TEAL)), sticky="w")
        s.layout("TCheckbutton", [
            ("Tick.indicator", {"side": "left", "sticky": "w"}),
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                ("Checkbutton.padding", {"sticky": "nswe", "children": [
                    ("Checkbutton.label", {"sticky": "w"}),
                ]}),
            ]}),
        ])
        for name, bg in (("TCheckbutton", PAPER), ("Base.TCheckbutton", CANVAS)):
            s.configure(name, background=bg, foreground=TEXT, padding=(px(4), 1))
            s.map(name, background=[("active", bg), ("disabled", bg)],
                  foreground=[("disabled", DISABLED), ("active", TEAL)])

    def _buttons(self):
        s, px = self.style, self.px
        for style, name, base, fg, edge, hover, down, bg in (
            ("TButton", "Default", "#f8fafc", TEXT, "#cbd7e3", "#e7eff6", "#dce6ef", PAPER),
            ("Action.TButton", "Action", PAPER, TEAL, "#98c8c0", HOVER, "#d6f1ec", CANVAS),
            ("Run.TButton", "Run", TEAL, PAPER, TEAL, "#005b54", "#004840", CANVAS),
            ("Stop.TButton", "Stop", "#fff3f4", RED, "#efb0b7", "#ffe4e6", "#ffd9df", CANVAS),
            ("Quiet.TButton", "Quiet", CANVAS, TEXT, CANVAS, "#e5ecf4", "#dee8f1", CANVAS),
        ):
            self._element(name, base, edge, states=[
                ("disabled", "#edf1f5", "#dfe6ed"), ("pressed", down, fg),
                ("focus", hover, INK), ("active", hover, edge),
            ])
            s.layout(style, [(name, {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": ""}),
                ]}),
            ]})])
            s.configure(style, foreground=fg, background=bg, anchor="center", width=0, space=px(6),
                        padding=(px(12), px(7 if style == "TButton" else 9)),
                        font=self.regular if style in ("TButton", "Quiet.TButton") else self.strong)
            s.map(style, foreground=[("disabled", DISABLED)], background=[("active", bg), ("disabled", bg)])

    def _navigation(self):
        s, px = self.style, self.px
        s.configure("TNotebook", background=PAPER, borderwidth=0, tabmargins=0, tabposition="nw")
        s.layout("TNotebook", [("Frame.border", {"sticky": "nswe"})])
        def line(color, bg):
            def draw(pen, n):
                pen.rectangle((0, 0, n, n), fill=bg)
                pen.rectangle((0, n-px(3)*4, n, n), fill=color)
            return self._image(("tab", color, bg), 36, draw)
        s.element_create("Nav", "image", line(PAPER, PAPER), ("selected", line(TEAL, HOVER)),
                         ("active", line(RULE, "#f5f8fc")), border=(1, 1, 1, px(3)), padding=0,
                         height=0, width=0, sticky="nswe")
        s.layout("TNotebook.Tab", [("Nav", {"sticky": "nswe", "children": [
            ("Notebook.padding", {"sticky": "nswe", "children": [
                ("Notebook.focus", {"sticky": "nswe", "children": [
                    ("Notebook.label", {"sticky": ""}),
                ]}),
            ]}),
        ]})])
        s.configure("TNotebook.Tab", foreground=MUTED, background=PAPER, font=self.strong,
                    padding=(px(14), px(9), px(14), px(11)))
        s.map("TNotebook.Tab", foreground=[("disabled", DISABLED), ("selected", TEAL), ("active", INK)],
              padding=[], expand=[("selected", (0, 0, 0, 0))])

    def _indicators(self):
        s, px = self.style, self.px
        def strip(color):
            return self._image(("track", color), 50, lambda pen, n: pen.rectangle((0, 0, n, n), fill=color))
        for name, color in (("Bar.trough", "#e5edf3"), ("Bar.pbar", TEAL)):
            s.element_create(name, "image", strip(color), height=px(5), border=0, sticky="nswe")
        s.layout("Horizontal.TProgressbar", [
            ("Bar.trough", {"sticky": "nswe", "children": [
                ("Bar.pbar", {"side": "left", "sticky": "ns"}),
            ]}),
        ])
        s.element_create("Track.thumb", "image", strip("#c2d0df"), ("active", strip("#8195ac")),
                         height=px(24), width=px(8), border=0, sticky="nswe")
        s.layout("Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Track.thumb", {"sticky": "nswe"}),
            ]}),
        ])
        s.configure("Vertical.TScrollbar", background="#c6d3e2", troughcolor=PAPER,
                    bordercolor=PAPER, lightcolor=PAPER, darkcolor=PAPER, arrowsize=px(10))
        s.map("Vertical.TScrollbar", background=[("active", "#98abbf")])

    def icon(self, name, size=18, color=TEXT):
        """Draw line icons on a 24-unit grid using the current display scale."""
        def draw(pen, n):
            def points(*coords):
                return [round(c * (n - 1) / 24) for c in coords]

            stroke = round(n * .075)

            def line(*coords, fill=color):
                pen.line(points(*coords), fill=fill, width=stroke, joint="curve")

            def box(x, y, x1, y1, r=2, fill=None, edge=color):
                pen.rounded_rectangle(points(x, y, x1, y1), radius=n*r/24, fill=fill, outline=edge, width=stroke)

            if name == "logo":
                box(0, 0, 24, 24, 6, TEAL)
                line(6, 8, 6, 19, 15, 19, fill="#7cdacf")
                pen.polygon(points(9, 5, 15, 5, 19, 9, 19, 16, 9, 16), fill=PAPER)
                pen.polygon(points(15, 5, 15, 9, 19, 9), fill="#7cdacf")
                line(11, 12, 17, 12)
            elif name in ("tick", "box"):
                box(2, 2, 22, 22, 4, color if name == "tick" else PAPER)
                if name == "tick":
                    line(6, 12, 10, 16, 18, 8, fill=PAPER)
            elif name == "folder":
                line(2, 7, 2, 5, 9, 5, 12, 8, 21, 8, 21, 19, 2, 19, 2, 7)
                line(2, 11, 21, 11)
            elif name == "file":
                line(5, 21, 5, 3, 14, 3, 19, 8, 19, 21, 5, 21)
                line(14, 3, 14, 8, 19, 8)
                line(8, 12, 16, 12)
                line(8, 16, 14, 16)
            elif name == "scan":
                for x, dx in ((3, 5), (21, -5)):
                    for y, dy in ((3, 5), (21, -5)):
                        line(x, y+dy, x, y, x+dx, y)
                line(7, 9, 17, 9)
                line(7, 13, 17, 13)
                line(7, 17, 13, 17)
            elif name == "run":
                pen.polygon(points(5, 3, 21, 12, 5, 21), fill=color)
            elif name == "stop":
                box(4, 4, 20, 20, 3, color)
            elif name == "preview":
                line(1, 12, 5, 7, 9, 5, 15, 5, 19, 7, 23, 12, 19, 17, 15, 19, 9, 19, 5, 17, 1, 12)
                pen.ellipse(points(9, 9, 15, 15), fill=color)
            elif name == "settings":
                for x, y in ((9, 5), (15, 12), (9, 19)):
                    line(2, y, 22, y)
                    pen.ellipse(points(x-3, y-3, x+3, y+3), outline=color, fill=PAPER, width=stroke)
            elif name == "cpu":
                box(5, 5, 19, 19)
                box(9, 9, 15, 15, 1)
                for pos in (8, 12, 16):
                    for edge, end in ((5, 2), (19, 22)):
                        line(pos, edge, pos, end)
                        line(edge, pos, end, pos)
            elif name == "activity":
                line(1, 13, 6, 13, 10, 4, 14, 20, 18, 11, 23, 11)
            elif name == "arrow":
                line(5, 9, 10, 14, 15, 9)

        return self._image((name, size, color), size, draw)


class FormPage(ttk.Frame):
    """Keep the tab strip and job controls visible when a form needs scrolling."""

    WHEEL_EVENTS = ("<MouseWheel>", "<Button-4>", "<Button-5>")

    def __init__(self, book, title, ui):
        super().__init__(book)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background=PAPER,
                                width=1, height=1, yscrollincrement=1)
        self.bar = ttk.Scrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.canvas, padding=(ui.px(16), ui.px(10)))
        self.body.columnconfigure(1, weight=1)
        self.window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._measure)
        self.canvas.bind("<Configure>", self._resize)
        book.add(self, text=title)

    def _measure(self, event):
        self.canvas.configure(height=event.height, scrollregion=(0, 0, event.width, event.height))
        self._overflow(event.height > self.canvas.winfo_height())

    def _resize(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        self._overflow(self.body.winfo_reqheight() > event.height)

    def _overflow(self, scrolling):
        if scrolling:
            self.bar.pack(side="right", fill="y")
        elif self.bar.winfo_manager():
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def reveal(self, widget):
        if self.bar.winfo_manager():
            y = widget.winfo_rooty() - self.canvas.winfo_rooty()
            bottom = y + widget.winfo_height() - self.canvas.winfo_height()
            if y < 0 or bottom > 0:
                self.canvas.yview_scroll(y - 4 if y < 0 else bottom + 4, "units")

    def bind_pickers(self):
        # A closed Tk combobox changes values on wheel events before they
        # reach the containing window. Scroll the form instead. The open
        # drop-down list is a separate widget with native scrolling.
        for field in self.body.winfo_children():
            if isinstance(field, ttk.Combobox):
                for event in self.WHEEL_EVENTS:
                    field.bind(event, self.handle_event)

    @staticmethod
    def handle_event(event):
        widget = event.widget
        while isinstance(widget, tk.Widget) and not isinstance(widget, FormPage):
            widget = widget.master
        if isinstance(widget, FormPage):
            if event.type == tk.EventType.FocusIn:
                # Tk sends FocusIn to the field and all its ancestors.
                if event.widget.master is widget.body:
                    widget.reveal(event.widget)
            else:
                if widget.bar.winfo_manager():
                    direction = -1 if event.num == 4 or event.delta > 0 else 1
                    widget.canvas.yview_scroll(direction * 42, "units")
                return "break"


class EntryHint(ttk.Label):
    """A hint is never part of the selected path or of saved preferences."""

    def __init__(self, field, variable, inset, browse=None):
        super().__init__(field, style="Hint.TLabel", cursor="xterm")
        self.variable, self.inset = variable, inset
        self.bind("<Button-1>", lambda _: browse() if browse and field.instate(["readonly"]) else field.focus_set())
        field.bind("<FocusIn>", self.refresh, add=True)
        field.bind("<FocusOut>", self.refresh, add=True)
        variable.trace_add("write", self.refresh)

    def show(self, text):
        self.configure(text=text, cursor="hand2" if self.master.instate(["readonly"]) else "xterm")
        self.refresh()

    def refresh(self, *_):
        if (self.variable.get() or self.master.instate(["disabled"])
                or self.master.instate(["focus", "!readonly"])):
            self.place_forget()
        else:
            self.place(x=self.inset, rely=.5, anchor="w", relwidth=1, width=-2*self.inset)
