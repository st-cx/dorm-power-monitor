"""Filter all retained diagnostics without creating a widget per cell."""

from ..query_history import load_history, query_history_summary
from .kit import Table, button, frame, label, panel, select

TRIGGERS = {
    "manual": "单间查询",
    "manual_all": "批量查询",
    "background": "后台采集",
    "silent": "静默采集",
}
RESULTS = {
    "balance_changed": "余额变化",
    "confirmed_no_change": "余额未变",
    "time_advanced": "读数时间更新",
    "initial_record": "首次记录",
    "fetch_failed": "查询失败",
    "storage_failed": "写入失败",
}


class QueryHistoryView:
    def __init__(self, parent, app):
        self.app = app
        self.room_filter = "当前房间"
        self.status_filter = "全部状态"
        t = app.t
        self.wrap = panel(parent, t)
        self.wrap.pack(fill="both", expand=True)
        top = frame(self.wrap)
        top.pack(fill="x", padx=18, pady=(18, 6))
        self.summary = label(top, "", t["text"], 14, True)
        self.summary.pack(side="left")
        button(top, t, "刷新", self.refresh, width=62, style="link").pack(side="right")
        self.status_select = select(top, t, ["全部状态", "仅失败", "仅成功"], self._status_changed, 105)
        self.status_select.pack(side="right", padx=8)
        self.room_select = select(top, t, ["当前房间", "全部房间"], self._room_changed, 109)
        self.room_select.pack(side="right")
        self.detail = label(self.wrap, "", t["text_secondary"], 12, wraplength=615)
        self.detail.pack(side="bottom", fill="x", padx=20, pady=(0, 16))
        self.table = Table(
            self.wrap,
            t,
            [
                ("查询时间", 153),
                ("房间", 75),
                ("来源", 80),
                ("结果", 66),
                ("余额 / 度", 80),
                ("说明", 158),
            ],
        )
        self.table.tree.bind("<<TreeviewSelect>>", self._details)
        self.entries = []

    def _room_changed(self, value):
        self.room_filter = value
        self.refresh()

    def _status_changed(self, value):
        self.status_filter = value
        self.refresh()

    def _details(self, event=None):
        i = self.table.index()
        if i is None or i >= len(self.entries):
            self.detail.configure(text="保留最近 500 条查询。选择一行查看详细结果。")
            return
        row = self.entries[i]
        status = RESULTS.get(row.get("query_status"), "")
        text = str(row.get("message") or status)
        self.detail.configure(text=f"{row.get('time', '')}   {status}   {text}"[:280])

    def refresh(self):
        entries = load_history(self.app.core.query_history_file)
        if self.room_filter == "当前房间":
            entries = [x for x in entries if x.get("room_id") == self.app.core.current_room]
        if self.status_filter != "全部状态":
            entries = [x for x in entries if bool(x.get("success")) == (self.status_filter == "仅成功")]
        stats = query_history_summary(entries)
        self.summary.configure(
            text=f"共 {stats['total']} 条    成功 {stats['successful']}    失败 {stats['failed']}"
        )
        self.entries = entries[::-1]
        rows = []
        for x in self.entries:
            ok = x.get("success")
            amount = x.get("balance")
            note = RESULTS.get(x.get("query_status"), "") if ok else x.get("message")
            rows.append(
                (
                    (
                        x.get("time", ""),
                        x.get("room_id", ""),
                        TRIGGERS.get(x.get("trigger"), "采集"),
                        "成功" if ok else "失败",
                        f"{amount:.2f}" if ok and isinstance(amount, (float, int)) else "—",
                        str(note or x.get("message") or "—").split("\n")[0][:34],
                    ),
                    "" if ok else "danger",
                )
            )
        self.table.show(rows, "没有符合条件的记录")
        self._details()
