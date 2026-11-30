"""Map the two allowed analysis actions to actual window selection, never device I/O."""

from pathlib import Path

from PySide6.QtWidgets import QTableWidget


def table_columns(table):
    return {table.horizontalHeaderItem(i).text(): i for i in range(table.columnCount())}


def row_source(panel, table, row, columns):
    if "waveform" not in columns:
        return next(iter(panel.waveforms))
    # The report's numbered waveform label disambiguates equal basenames.
    index = int(table.item(row, columns["waveform"]).text().split(".", 1)[0]) - 1
    return list(panel.waveforms)[index]


def get_context(window):
    panel = window.analysis
    files = list(panel.waveforms)
    active = window.tabs.currentWidget() is panel
    current = panel.views.currentWidget() if active else None
    ctx = {
        "files": list(map(str, files)),
        "file": None,
        "samples_csv": None,
        "point": None,
        "sensor": None,
        "axis": None,
        "page": window.tabs.tabText(window.tabs.currentIndex()),
        "view": None,
        "busy": panel.task is not None,
        "rendered": False,
        "detail": panel.info.text() if active else None,
    }
    if current is None:
        return ctx
    ctx["view"] = panel.views.tabText(panel.views.currentIndex())
    source = files[0] if len(files) == 1 else None
    if current is panel.fft:
        ctx.update(
            view="fft",
            detail=current.status.text(),
            rendered=current.preview is not None,
        )
        if current.curve.currentIndex() >= 0:
            curve = current.curves[current.curve.currentIndex()]
            source = curve.source
            ctx.update(
                point=current.point.currentData(),
                sensor=current.sensor.currentData(),
                axis=current.axis.currentData(),
            )
    elif isinstance(current, QTableWidget):
        cols = table_columns(current)
        row = current.currentRow()
        if "x_ac_rms" in cols:
            ctx.update(view="rms", rendered=True)
        if row >= 0:
            source = row_source(panel, current, row, cols)
            if "point" in cols:
                ctx["point"] = int(current.item(row, cols["point"]).text())
            if "source" in cols:
                ctx["sensor"] = current.item(row, cols["source"]).text()
            header = current.horizontalHeaderItem(current.currentColumn()).text()
            if header[:2] in ("x_", "y_", "z_"):
                ctx["axis"] = header[0]
    if source is not None:
        samples = panel.waveforms[source] / "samples.csv"
        ctx["file"] = str(source)
        if samples.is_file():
            ctx["samples_csv"] = str(samples)
        elif source.suffix.lower() == ".csv":
            ctx["samples_csv"] = str(source)
    return ctx


def show_analysis(window, *, file, point, sensor, axis, view):
    panel = window.analysis
    if panel.task is not None:
        raise ValueError("APP_BUSY")
    if (
        not isinstance(file, str)
        or type(point) is not int
        or sensor not in ("gyro", "accel")
    ):
        raise ValueError("无效的文件、测点或传感器。")
    source = Path(file).resolve()
    if source not in panel.waveforms:
        raise ValueError("FILE_NOT_LOADED")
    if (
        view not in ("fft", "rms")
        or axis not in ("x", "y", "z", "magnitude")
        or (view == "rms" and axis == "magnitude")
    ):
        raise ValueError("无效的视图或轴。")
    if view == "fft":
        widget = panel.fft
        for i, curve in enumerate(widget.curves):
            if curve.source == source and any(
                p == point and sensor in sensors for p, _, sensors in curve.points
            ):
                widget.curve.setCurrentIndex(i)
                widget.point.setCurrentIndex(widget.point.findData(point))
                widget.sensor.setCurrentIndex(widget.sensor.findData(sensor))
                widget.axis.setCurrentIndex(widget.axis.findData(axis))
                panel.views.setCurrentWidget(widget)
                panel.start_fft()
                return get_context(window)
    else:
        for i in range(panel.views.count()):
            table = panel.views.widget(i)
            if not isinstance(table, QTableWidget):
                continue
            cols = table_columns(table)
            if "x_ac_rms" not in cols:
                continue
            for row in range(table.rowCount()):
                if (
                    row_source(panel, table, row, cols) == source
                    and int(table.item(row, cols["point"]).text()) == point
                    and table.item(row, cols["source"]).text() == sensor
                ):
                    table.setCurrentCell(row, cols[f"{axis}_ac_rms"])
                    table.scrollToItem(table.currentItem())
                    panel.views.setCurrentWidget(table)
                    window.tabs.setCurrentWidget(panel)
                    return get_context(window)
    raise ValueError("测点或传感器在所选文件中不存在。")
