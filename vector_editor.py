import os
import sys
import tkinter as tk
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from tkinter import colorchooser, ttk
from zipfile import ZipFile, is_zipfile


SELECT = "Выбор"
RECTANGLE = "Прямоугольник"
ELLIPSE = "Эллипс"
MIN_SIZE = 16
SHIFT = 0x0001
BLUE = "#2563eb"


@dataclass(frozen=True)
class Figure:
    # хранит тип фигуры, её координаты и оформление
    kind: str
    # координаты левого верхнего и правого нижнего углов
    box: tuple[int, int, int, int]
    fill: str = "#bfdbfe"
    outline: str = BLUE
    width: int = 2


@dataclass(frozen=True)
class Drag:
    # хранит начальное положение мыши и фигуру, с которой сейчас работаем
    start: tuple[int, int]
    figure: Figure
    index: int | None = None
    handle: tuple[int, int] = (0, 0)


State = tuple[list[Figure], int | None]


class VectorEditor:
    # управляет окном редактора, фигурами на холсте и историей действий
    undo_button: ttk.Button
    redo_button: ttk.Button
    fill_button: tk.Button
    outline_button: tk.Button
    width_box: ttk.Combobox
    front_button: ttk.Button
    back_button: ttk.Button
    delete_button: ttk.Button

    def __init__(self, root: tk.Tk) -> None:
        # создаём окно, пустой холст и привязки для мыши и клавиатуры
        self.window = root
        self.figures: list[Figure] = []
        self.selected: int | None = None
        self.drag: Drag | None = None
        self.undo_stack: list[State] = []
        self.redo_stack: list[State] = []
        self.items: dict[int, int] = {}
        self.handles: dict[int, tuple[int, int]] = {}

        self.tool = tk.StringVar(root, SELECT)
        self.details = tk.StringVar(root)
        self.width = tk.StringVar(root)
        self.hint = tk.StringVar(root)
        self.count = tk.StringVar(root)

        root.title("Векторный редактор · Лабораторная работа № 2")
        root.geometry("1060x690")
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Векторный редактор", font=("Segue UI", 21, "bold")).pack(anchor="w")
        self.make_toolbar(frame)

        status = ttk.Frame(frame)
        status.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Label(status, textvariable=self.hint).pack(side="left")
        ttk.Label(status, textvariable=self.count).pack(side="right")

        workspace = ttk.Frame(frame)
        workspace.pack(fill="both", expand=True)
        self.make_properties(workspace)
        self.canvas = tk.Canvas(workspace, bg="white", highlightcolor="#a8b4c7", highlightthickness=1)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.motion)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        root.bind("<Delete>", lambda event: self.delete())
        root.bind("<Escape>", lambda event: self.escape())
        root.bind("<Control-z>", lambda event: self.undo())
        root.bind("<Control-y>", lambda event: self.redo())
        root.bind("<Control-Shift-Z>", lambda event: self.redo())
        self.change_tool()
        root.update_idletasks()
        root.minsize(max(850, root.winfo_reqwidth()), max(540, root.winfo_reqheight()))

    def make_toolbar(self, parent: ttk.Frame) -> None:
        # собираем кнопки выбора инструмента, добавления фигур и истории
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill="x", pady=12)
        tools = ttk.LabelFrame(toolbar, text="Инструмент", padding=5)
        tools.pack(side="left", padx=(0, 10))
        for name in (SELECT, RECTANGLE, ELLIPSE):
            ttk.Radiobutton(tools, text=name, value=name, variable=self.tool,
                            command=self.change_tool).pack(side="left", padx=3)

        add = ttk.LabelFrame(toolbar, text="Добавить на холст", padding=5)
        add.pack(side="left")
        ttk.Button(add, text="+ Прямоугольник",
                   command=lambda: self.add_default(RECTANGLE)).pack(side="left", padx=2)
        ttk.Button(add, text="+ Эллипс",
                   command=lambda: self.add_default(ELLIPSE)).pack(side="left", padx=2)

        history = ttk.LabelFrame(toolbar, text="История", padding=5)
        history.pack(side="right")
        self.undo_button = ttk.Button(history, text="Отменить", command=self.undo)
        self.redo_button = ttk.Button(history, text="Повторить", command=self.redo)
        for button in (self.undo_button, self.redo_button):
            button.pack(side="left", padx=2)

    def make_properties(self, parent: ttk.Frame) -> None:
        # собираем боковую панель для оформления, порядка слоёв и удаления
        panel = ttk.LabelFrame(parent, text="Свойства", padding=12)
        panel.pack(side="right", fill="y", padx=(12, 0))
        ttk.Label(panel, textvariable=self.details, width=25).pack(anchor="w", pady=(0, 12))
        self.fill_button = self.make_color_button(panel, "Заливка", "fill")
        self.outline_button = self.make_color_button(panel, "Граница", "outline")
        ttk.Label(panel, text="Толщина границы, пикс.").pack(anchor="w")
        self.width_box = ttk.Combobox(panel, values=[str(i) for i in range(21)],
                                      textvariable=self.width, width=10)
        self.width_box.pack(fill="x", pady=(4, 12))
        self.width_box.bind("<<ComboboxSelected>>", self.change_width)

        self.front_button = ttk.Button(panel, text="На передний план", command=lambda: self.reorder(True))
        self.back_button = ttk.Button(panel, text="На задний план", command=lambda: self.reorder(False))
        self.delete_button = ttk.Button(panel, text="Удалить фигуру", command=self.delete)
        for button in (self.front_button, self.back_button, self.delete_button):
            button.pack(fill="x", pady=2)

    def make_color_button(self, panel: ttk.LabelFrame, label: str, part: str) -> tk.Button:
        # создаём одну строку с подписью и кнопкой выбора цвета
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 8))
        ttk.Label(row, text=label).pack(side="left")
        button = tk.Button(row, width=9, command=lambda: self.choose_color(part))
        button.pack(side="right")
        return button

    def refresh(self) -> None:
        # обновляем холст и панель свойств после изменения фигур или выделения
        self.draw()
        index = self.selected
        figure = self.figures[index] if index is not None else None
        if figure is None:
            self.details.set("Фигура не выбрана\n")
        else:
            x1, y1, x2, y2 = figure.box
            self.details.set(f"{figure.kind}\n{x2 - x1} × {y2 - y1} пикс.")
        for button, color in ((self.fill_button, figure.fill if figure else ""),
                              (self.outline_button, figure.outline if figure else "")):
            background = color or "#f0f0f0"
            red, green, blue = button.winfo_rgb(background)
            foreground = "white" if 299 * red + 587 * green + 114 * blue < 32768000 else "black"
            button.configure(text=color.upper() or "—", bg=background, fg=foreground,
                             activebackground=background, activeforeground=foreground,
                             state="normal" if figure else "disabled")
        self.width.set(str(figure.width) if figure else "")
        self.width_box.configure(state="readonly" if figure else "disabled")

        for button, enabled in (
            (self.undo_button, bool(self.undo_stack)),
            (self.redo_button, bool(self.redo_stack)),
            (self.front_button, index is not None and index < len(self.figures) - 1),
            (self.back_button, index is not None and index > 0),
            (self.delete_button, figure is not None),
        ):
            button.state(["!disabled"] if enabled else ["disabled"])
        self.count.set(f"Объектов: {len(self.figures)}")

    def draw(self, preview: Figure | None = None) -> None:
        # рисуем фигуры по порядку, затем рамку и маркеры выделения
        self.canvas.delete("all")
        self.items.clear()
        self.handles.clear()
        figures = self.figures.copy()
        selected = self.selected
        # пока мышь зажата, меняем только картинку на холсте
        if preview is not None and self.drag is not None:
            selected = self.drag.index
            if selected is None:
                figures.append(preview)
            else:
                figures[selected] = preview

        for index, figure in enumerate(figures):
            draw_shape = self.canvas.create_rectangle if figure.kind == RECTANGLE else self.canvas.create_oval
            item = draw_shape(figure.box, fill=figure.fill,
                              outline=figure.outline if figure.width else "", width=figure.width)
            self.items[item] = index

        if selected is not None:
            x1, y1, x2, y2 = figures[selected].box
            self.canvas.create_rectangle(x1, y1, x2, y2, outline=BLUE, dash=(4, 3))
            # -1 и 1 обозначают стороны, 0 означает середину
            for side_x, x in enumerate((x1, (x1 + x2) // 2, x2), start=-1):
                for side_y, y in enumerate((y1, (y1 + y2) // 2, y2), start=-1):
                    if (side_x, side_y) != (0, 0):
                        marker = self.canvas.create_rectangle(x - 3, y - 3, x + 3, y + 3,
                                                              fill="white", outline=BLUE)
                        self.handles[marker] = (side_x, side_y)

    def change_tool(self) -> None:
        # меняем курсор и подсказку при переключении инструмента
        self.drag = None
        tool = self.tool.get()
        if tool == SELECT:
            self.hint.set("Потяните за фигуру, чтобы переместить её, или за маркер, чтобы изменить размер.")
        elif tool == ELLIPSE:
            self.hint.set("Потяните мышью по холсту. С Shift получится окружность.")
        else:
            self.hint.set("Потяните мышью по холсту. С Shift получится квадрат.")
        self.canvas.configure(cursor="arrow" if tool == SELECT else "crosshair")
        self.refresh()

    def press(self, event: tk.Event[tk.Canvas]) -> None:
        # при нажатии запоминаем начало рисования или выбираем фигуру либо маркер
        self.canvas.focus_set()
        self.drag = None
        x, y = event.x, event.y
        if self.tool.get() != SELECT:
            self.drag = Drag((x, y), Figure(self.tool.get(), (x, y, x, y)))
            return

        # холст возвращает объекты снизу вверх, поэтому начинаем с верхнего
        items = tuple(reversed(self.canvas.find_overlapping(x, y, x + 1, y + 1)))
        handle = next((self.handles[item] for item in items if item in self.handles), None)
        if handle is None:
            self.selected = next((self.items[item] for item in items if item in self.items), None)
        index = self.selected
        if index is not None:
            self.drag = Drag((x, y), self.figures[index], index, handle or (0, 0))
        self.refresh()

    def drag_figure(self, drag: Drag, event: tk.Event[tk.Canvas]) -> Figure | None:
        # считаем новые координаты фигуры по смещению мыши от начальной точки
        start_x, start_y = drag.start
        right, bottom = self.canvas.winfo_width() - 1, self.canvas.winfo_height() - 1
        dx = min(max(1, event.x), right) - start_x
        dy = min(max(1, event.y), bottom) - start_y
        x1, y1, x2, y2 = drag.figure.box
        side_x, side_y = drag.handle
        if drag.index is None:
            if max(abs(dx), abs(dy)) < 4:
                return None
            size_x, size_y = max(abs(dx), MIN_SIZE), max(abs(dy), MIN_SIZE)
            # с зажатым shift ширина и высота совпадают
            if int(event.state) & SHIFT:
                size_x = size_y = min(size_x, size_y)
            end_x = start_x + (size_x if dx >= 0 else -size_x)
            end_y = start_y + (size_y if dy >= 0 else -size_y)
            box = min(start_x, end_x), min(start_y, end_y), max(start_x, end_x), max(start_y, end_y)
        elif drag.handle == (0, 0):
            dx = min(max(dx, min(0, 1 - x1)), max(0, right - x2))
            dy = min(max(dy, min(0, 1 - y1)), max(0, bottom - y2))
            box = x1 + dx, y1 + dy, x2 + dx, y2 + dy
        else:
            # маркер двигает только свою сторону, противоположная остаётся на месте
            if side_x == -1:
                x1 = min(x1 + dx, x2 - MIN_SIZE)
            elif side_x == 1:
                x2 = max(x2 + dx, x1 + MIN_SIZE)
            if side_y == -1:
                y1 = min(y1 + dy, y2 - MIN_SIZE)
            elif side_y == 1:
                y2 = max(y2 + dy, y1 + MIN_SIZE)
            box = x1, y1, x2, y2
        return replace(drag.figure, box=box)

    def motion(self, event: tk.Event[tk.Canvas]) -> None:
        # показываем предварительный результат, пока кнопка мыши зажата
        if self.drag is not None:
            self.draw(self.drag_figure(self.drag, event))

    def release(self, event: tk.Event[tk.Canvas]) -> None:
        # после отпускания мыши сохраняем результат рисования или изменения
        drag = self.drag
        if drag is None:
            return
        self.drag = None
        figure = self.drag_figure(drag, event)
        if figure is None:
            self.refresh()
        elif drag.index is None:
            self.add(figure)
        else:
            self.update_figure(figure)

    def add_default(self, kind: str) -> None:
        # добавляем фигуру готового размера рядом с центром холста
        offset = (len(self.figures) % 7) * 14
        x = self.canvas.winfo_width() // 2 + offset
        y = self.canvas.winfo_height() // 2 + offset
        self.add(Figure(kind, (x - 70, y - 46, x + 70, y + 46)))

    def add(self, figure: Figure) -> None:
        # добавляем фигуру поверх остальных и сразу выделяем её
        self.save_history()
        self.figures.append(figure)
        self.selected = len(self.figures) - 1
        self.tool.set(SELECT)
        self.change_tool()

    def update_figure(self, figure: Figure) -> None:
        # заменяем выделенную фигуру и пополняем историю, если есть изменения
        index = self.selected
        if index is not None:
            if self.figures[index] != figure:
                self.save_history()
                self.figures[index] = figure
        self.refresh()

    def choose_color(self, part: str) -> None:
        # открываем диалог и применяем выбранный цвет к заливке или границе
        index = self.selected
        if index is None:
            return
        figure = self.figures[index]
        initial = figure.fill if part == "fill" else figure.outline
        title = "Цвет заливки" if part == "fill" else "Цвет границы"
        _, color = colorchooser.askcolor(color=initial, parent=self.window, title=title)
        if color is not None:
            self.update_figure(replace(figure, **{part: color}))

    def change_width(self, _event: tk.Event[ttk.Combobox]) -> None:
        # применяем толщину границы из выпадающего списка
        index = self.selected
        if index is not None:
            self.update_figure(replace(self.figures[index], width=int(self.width.get())))

    def delete(self) -> None:
        # удаляем выделенную фигуру, предварительно сохранив её в истории
        index = self.selected
        if index is not None:
            self.save_history()
            del self.figures[index]
            self.selected = None
            self.refresh()

    def reorder(self, to_front: bool) -> None:
        # меняем место фигуры в списке, от которого зависит порядок отрисовки
        index = self.selected
        if index is None:
            return
        target = len(self.figures) - 1 if to_front else 0
        self.save_history()
        self.figures.insert(target, self.figures.pop(index))
        self.selected = target
        self.refresh()

    def escape(self) -> None:
        # прерываем действие мышью или снимаем выделение, если действия нет
        if self.drag is None:
            self.selected = None
        self.tool.set(SELECT)
        self.change_tool()

    def save_history(self) -> None:
        # запоминаем состояние перед изменением и сбрасываем историю повтора
        # фигуры неизменяемые, поэтому для снимка хватает копии списка
        self.undo_stack.append((self.figures.copy(), self.selected))
        self.redo_stack.clear()
        self.drag = None

    def restore(self, source: list[State], target: list[State]) -> None:
        # восстанавливаем снимок и сохраняем текущее состояние в другом списке
        if source:
            target.append((self.figures, self.selected))
            self.figures, self.selected = source.pop()
            self.drag = None
            self.refresh()

    def undo(self) -> None:
        # возвращаем состояние до последнего действия
        self.restore(self.undo_stack, self.redo_stack)

    def redo(self) -> None:
        # возвращаем состояние после отменённого действия
        self.restore(self.redo_stack, self.undo_stack)


def open_window(stack: ExitStack) -> tk.Tk:
    # открываем окно, при необходимости подставляем временные файлы tcl/tk
    try:
        return tk.Tk()
    except tk.TclError as error:
        if sys.platform != "win32" or not any(
            message in str(error)
            for message in ("Cannot find a usable init.tcl", "Can't find a usable tk.tcl")
        ):
            raise

        # в установленном python tk не видит скрипты в своих dll, достаём их во временную папку
        dlls = Path(sys.base_prefix) / "DLLs"
        libraries = (("tcl90.dll", "tcl_library", "TCL_LIBRARY"), ("tcl9tk90.dll", "tk_library", "TK_LIBRARY"))
        if any(variable in os.environ or not is_zipfile(dlls / name) for name, _, variable in libraries):
            raise
        runtime = Path(stack.enter_context(TemporaryDirectory(prefix="vector-editor-tk-")))
        for name, folder, variable in libraries:
            with ZipFile(dlls / name) as archive:
                archive.extractall(runtime, (file for file in archive.namelist() if file.startswith(folder + "/")))
            os.environ[variable] = str(runtime / folder)
            stack.callback(os.environ.__delitem__, variable)
        return tk.Tk()


with ExitStack() as cleanup:
    window = open_window(cleanup)
    editor = VectorEditor(window)
    window.mainloop()
