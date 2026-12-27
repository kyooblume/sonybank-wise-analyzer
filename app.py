import csv
import io
import inspect
import json
import hashlib
import os
import re
import unicodedata
import uuid
from datetime import date
from pathlib import Path

import pandas as pd
import pdfplumber
import plotly.express as px
import streamlit as st


CATEGORIES_FILE = Path(__file__).with_name("categories.json")
CATEGORIES_EXAMPLE_FILE = Path(__file__).with_name("categories.example.json")
TRIPS_FILE = Path(__file__).with_name("trips.json")
SETTINGS_FILE = Path(__file__).with_name("settings.json")
EXCLUDED_FILE = Path(__file__).with_name("excluded.json")
MANUAL_FILE = Path(__file__).with_name("manual_expenses.json")
DELETED_FILE = Path(__file__).with_name("deleted.json")
CATEGORY_EDITS_FILE = Path(__file__).with_name("category_edits.json")
VIEW_FILE = Path(__file__).with_name("view_state.json")


def data_dir():
    """明細ファイルの保存先。クラウド同期やGitHubに混ざらないよう、アプリとは別の場所に置く。"""
    custom = os.environ.get("SONYBANK_DATA_DIR")
    if custom:
        return Path(custom)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "sonybank-analyzer"
    return Path.home() / ".sonybank-analyzer"

CATEGORY_NAMES = [
    "外食・デリバリー・カフェ",
    "サブスク・通信・生活費",
    "寮費",
    "宿泊",
    "航空・長距離移動",
    "電車・バス・現地交通",
    "旅行予約・荷物預かり",
    "観光・体験",
    "スーパー・食料品",
    "日用品・ショッピング",
    "その他",
]

CATEGORY_THEME = {
    "外食・デリバリー・カフェ": ("🍽", "#DD6B20"),
    "サブスク・通信・生活費": ("📱", "#B7791F"),
    "寮費": ("🏠", "#D69E2E"),
    "宿泊": ("🏨", "#805AD5"),
    "航空・長距離移動": ("✈️", "#3182CE"),
    "電車・バス・現地交通": ("🚃", "#319795"),
    "旅行予約・荷物預かり": ("🧳", "#E53E3E"),
    "観光・体験": ("🎟", "#D53F8C"),
    "スーパー・食料品": ("🛒", "#38A169"),
    "日用品・ショッピング": ("🛍", "#805AD5"),
    "その他": ("❓", "#718096"),
}

DEFAULT_JPY_RATES = {
    "GBP": 195.0,
    "EUR": 165.0,
    "USD": 150.0,
    "SGD": 115.0,
    "CZK": 7.0,
    "HUF": 0.42,
}

DEFAULT_RULES = {
    "外食・デリバリー・カフェ": [
        "UBER *EATS",
        "UBER EATS",
        "DELIVEROO",
        "MCDONALD",
        "BURGER KING",
        "KFC",
        "SUBWAY",
        "STARBUCKS",
        "COSTA COFFEE",
        "PIZZA HUT",
        "DOMINO",
    ],
    "サブスク・通信・生活費": [
        "UBER *ONE",
        "NETFLIX",
        "SPOTIFY",
        "GOOGLE PLAY",
        "APPLE.COM/BILL",
        "VODAFONE",
    ],
    "寮費": [
        "STUDENT ACCOMMODATION",
        "STUDENT HOUSING",
    ],
    "宿泊": [
        "BOOKING.COM",
        "AIRBNB",
        "AGODA",
        "EXPEDIA",
        "HOSTELWORLD",
        "HILTON",
        "MARRIOTT",
        "IBIS",
    ],
    "航空・長距離移動": [
        "RYANAIR",
        "EASYJET",
        "LUFTHANSA",
        "BRITISH AIRWAYS",
        "KLM",
        "FLIXBUS",
        "EUROSTAR",
    ],
    "電車・バス・現地交通": [
        "TRAINLINE",
        "UBER",
        "BOLT",
        "LYFT",
    ],
    "旅行予約・荷物預かり": [
        "TRIP.COM",
        "STASHER",
    ],
    "観光・体験": [
        "GETYOURGUIDE",
        "KLOOK",
        "TIQETS",
        "VIATOR",
        "MUSEUM",
    ],
    "スーパー・食料品": [
        "TESCO",
        "ALDI",
        "LIDL",
        "CARREFOUR",
        "SPAR",
        "WALMART",
    ],
    "日用品・ショッピング": [
        "AMAZON",
        "AMZNMKTPLACE",
        "AMZN MARKETPLACE",
        "IKEA",
        "H&M",
        "ZARA",
        "UNIQLO",
        "PRIMARK",
    ],
    "その他": [],
}


st.set_page_config(
    page_title="ソニー銀行・Wise 支出アナライザー",
    page_icon="🏦",
    layout="wide",
)

st.markdown(
    """
    <style>
    [data-testid="stAppViewContainer"] { background: #F7F9FC; }
    [data-testid="stSidebar"] { background: #FFFFFF; }
    [data-testid="stMetric"] {
        background: #FFFFFF;
        border: 1px solid #E8EDF4;
        border-radius: 14px;
        padding: 18px 20px;
    }
    .block-container { padding-top: 4.5rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


def format_currency(amount, currency):
    amount = float(amount)
    if currency == "JPY":
        return f"¥{amount:,.0f}"
    if currency == "GBP":
        return f"£{amount:,.2f}"
    if currency == "EUR":
        return f"€{amount:,.2f}"
    if currency == "USD":
        return f"${amount:,.2f}"
    return f"{amount:,.2f} {currency}"


def local_amount_text(rows):
    """現地通貨ごとの合計を「£320.50 + 500.00 CZK」の形にする（円換算の大きい順）。"""
    if rows.empty:
        return ""
    local = rows["現地金額"].notna() & rows["現地通貨"].fillna("").ne("")
    totals = (
        pd.DataFrame({
            "通貨": rows["現地通貨"].where(local, rows["通貨"]),
            "金額": rows["現地金額"].where(local, rows["金額"]).astype(float),
            "円": rows["日本円換算額"],
        })
        .groupby("通貨")
        .sum()
        .sort_values("円", ascending=False)
    )
    nonzero = totals[totals["金額"].abs().ge(0.005)]
    totals = totals.head(1) if nonzero.empty else nonzero
    return " + ".join(
        format_currency(amount, currency) for currency, amount in totals["金額"].items()
    )


def keyword_matches(store, keyword):
    parts = [p.strip() for p in normalize_text(keyword).split("*") if p.strip()]
    if not parts:
        return False
    # 単語の先頭からのみ一致。"*" は記号・空白だけを吸収する
    pattern = r"(?<![A-Z0-9])" + r"[^A-Z0-9]*".join(map(re.escape, parts))
    return re.search(pattern, normalize_text(store)) is not None


def load_rules():
    for rules_file in (CATEGORIES_FILE, CATEGORIES_EXAMPLE_FILE):
        if rules_file.exists():
            try:
                saved = json.loads(rules_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    rules = {}
                    for category in CATEGORY_NAMES:
                        values = saved.get(category, [])
                        rules[category] = [
                            str(value).strip()
                            for value in values
                            if str(value).strip()
                        ]
                    return rules
            except (json.JSONDecodeError, OSError):
                continue
    return {category: list(values) for category, values in DEFAULT_RULES.items()}


def save_rules(rules):
    CATEGORIES_FILE.write_text(
        json.dumps(rules, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def classify_store(store, rules):
    # 最も長い（具体的な）キーワードを優先。同じ長さならカテゴリ順
    best_length, best_category = 0, "その他"
    for category in CATEGORY_NAMES[:-1]:
        for keyword in rules.get(category, []):
            length = len(re.sub(r"[\s*]", "", normalize_text(keyword)))
            if length > best_length and keyword_matches(store, keyword):
                best_length, best_category = length, category
    return best_category


def parse_date(value):
    text = str(value or "").strip()
    text = re.sub(r"(\d+)年(\d+)月(\d+)日", r"\1/\2/\3", text)
    if re.fullmatch(r"\d{5}(\.\d+)?", text):  # Excelの日付シリアル値
        return pd.Timestamp("1899-12-30") + pd.Timedelta(days=int(float(text)))
    for date_format in ("%y/%m/%d", "%Y/%m/%d", "%Y-%m-%d"):
        try:
            return pd.to_datetime(text, format=date_format)
        except (ValueError, TypeError):
            continue
    return pd.to_datetime(text, errors="coerce")


def clean_store_name(value):
    text = str(value or "").replace("\r", "")
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    store = lines[0] if lines else ""
    store = re.sub(r"承認番号\s*[：:].*$", "", store).strip()
    return re.sub(r"\s+", " ", store).strip() or "不明"


DATE_RE = re.compile(r"(?<!\d)(?:\d{4}|\d{2})/\d{1,2}/\d{1,2}(?!\d)")
AMOUNT_RE = re.compile(
    r"[+-]?(?:[A-Z]{3}|[¥£€$])?[+-]?"
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:[A-Z]{3}|円)?-?"
)


def normalize_text(value):
    text = unicodedata.normalize("NFKC", str(value)).upper()
    return re.sub(r"\s+", " ", text).strip()


def cell_text(value):
    return "" if value is None or pd.isna(value) else str(value).strip()


def parse_amount(value):
    """金額として読めなければ None（0円とは区別する）。日付・承認番号は None。"""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", cell_text(value)).upper())
    text = re.sub(r"[−–—‐‑▲△]", "-", text)
    parenthesized = text.startswith("(") and text.endswith(")")
    if parenthesized:
        text = text[1:-1]
    if not AMOUNT_RE.fullmatch(text):
        return None
    amount = float(re.sub(r"[^\d.]", "", text))
    return -amount if parenthesized or "-" in text else amount


def parse_number(value):
    return parse_amount(value) or 0.0


def extract_currency(cell):
    match = re.search(r"(?<![A-Z])[A-Z]{3}(?![A-Z])", normalize_text(cell_text(cell)))
    return match.group(0) if match else ""


def split_pair(row, top_index, bottom_index):
    """（お取引側, ご利用側）を返す。同一セルなら1行目/2行目に分ける。"""
    def lines(index):
        if index is None or index >= len(row):
            return []
        return [x.strip() for x in cell_text(row[index]).splitlines() if x.strip()]

    top, bottom = lines(top_index), lines(bottom_index)
    if top_index == bottom_index:
        return (top + ["", ""])[:2]
    return (top + [""])[0], (bottom + [""])[0]


def resolve_payment(row, columns):
    """通貨と金額を必ず同じ段から取り、(決済通貨, 決済額, 現地通貨, 現地額) を返す。

    2段の通貨が違うときは、JPYの段を実際の引落額とみなす。
    段の対応が確定できなければ金額を None にし、呼び出し元で警告する。
    """
    currencies = [
        extract_currency(x)
        for x in split_pair(row, columns["cur_top"], columns["cur_bottom"])
    ]
    amounts = [
        parse_amount(x)
        for x in split_pair(row, columns["amt_top"], columns["amt_bottom"])
    ]
    pairs = [(c, a) for c, a in zip(currencies, amounts) if c or a is not None]
    if not pairs or any(not c or a is None for c, a in pairs):
        return next(filter(None, currencies), ""), None, "", None
    if len(pairs) == 1 or pairs[0][0] == pairs[1][0]:
        return (*pairs[0], *pairs[0])
    if pairs[0][0] == "JPY":
        return (*pairs[0], *pairs[1])
    if pairs[1][0] == "JPY":
        return (*pairs[1], *pairs[0])
    return pairs[0][0], None, "", None


def find_columns(table):
    for index, row in enumerate(table[:8]):
        if not any("お取引日" in cell_text(cell) for cell in row):
            continue
        # 見出しはセル内で折り返される（「お取引⏎通貨」）ため空白・改行を除いて照合する
        header = [normalize_csv_header(cell_text(cell)) for cell in row]
        if index + 1 < len(table) and any("ご利用" in cell_text(c) for c in table[index + 1]):
            for i, cell in enumerate(table[index + 1][:len(header)]):
                header[i] += "\n" + normalize_csv_header(cell_text(cell))

        def find(term):
            return next((i for i, text in enumerate(header) if term in text), None)

        columns = {
            "date": find("お取引日"), "store": find("お取引内容"),
            "cur_top": find("お取引通貨"), "cur_bottom": find("ご利用通貨"),
            "amt_top": find("お取引金額"), "amt_bottom": find("ご利用金額"),
            "width": len(header),
        }
        missing = [
            name for name, keys in (
                ("お取引内容", ("store",)),
                ("通貨", ("cur_top", "cur_bottom")),
                ("金額", ("amt_top", "amt_bottom")),
            ) if all(columns[key] is None for key in keys)
        ]
        if missing:
            raise ValueError("PDFの見出しを認識できません: " + "、".join(missing))
        return columns, table[index + 1:]
    return None, table


def merge_split_rows(rows, columns):
    """1取引が2行に割れた場合、承認番号のある下段を直前の行へ結合する。"""
    merged = []
    for row in rows:
        row = [cell_text(cell) for cell in row]
        is_lower = (
            len(row) == columns["width"]
            and not row[columns["date"]]
            and "承認番号" in row[columns["store"]]
        )
        if is_lower and merged and "承認番号" not in merged[-1][columns["store"]]:
            merged[-1] = [f"{a}\n{b}".strip() for a, b in zip(merged[-1], row)]
        else:
            merged.append(row)
    return merged


def extract_pdf(file, rules, exclude_zero):
    records, warnings = [], []
    columns = None
    with pdfplumber.open(io.BytesIO(file.getvalue())) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            for table in page.extract_tables():
                found, rows = find_columns(table)
                columns = found or columns  # 見出しのない2ページ目以降は前の列構成を引き継ぐ
                if columns is None or any(len(row) != columns["width"] for row in rows):
                    if any(DATE_RE.search(cell_text(c)) for row in rows for c in row):
                        warnings.append(f"{file.name} p.{page_number}: 列構成が不明な表を読み飛ばしました")
                    continue

                for row in merge_split_rows(rows, columns):
                    date_match = DATE_RE.match(row[columns["date"]])
                    if not date_match:
                        continue
                    store_cell = row[columns["store"]]
                    store = clean_store_name(store_cell)
                    approval = re.search(r"承認番号\s*[:：]\s*(\w+)", store_cell)
                    currency, amount, local_currency, local_amount = resolve_payment(row, columns)
                    date = parse_date(date_match.group(0))
                    if store == "不明" or not currency or amount is None or pd.isna(date):
                        warnings.append(
                            f"{file.name} p.{page_number}: {date_match.group(0)} {store} "
                            "の日付・通貨・金額を読み取れず、集計に含めていません"
                        )
                        continue
                    if exclude_zero and amount == 0:
                        continue
                    records.append({
                        "取引日": date,
                        "店舗名": store,
                        "承認番号": approval.group(1) if approval else "",
                        "通貨": currency,
                        "金額": amount,
                        "現地通貨": local_currency,
                        "現地金額": local_amount,
                        "カテゴリ": classify_store(store, rules),
                        "区分": "返金・キャンセル" if amount < 0 else "支払い",
                        "ファイル": file.name,
                        "ページ": page_number,
                        "資料種別": "Visaデビット",
                    })
    return records, warnings


def drop_cross_file_duplicates(frame):
    """別ファイルにある同じ取引だけを除く。同一ファイル内の同額利用は残す。"""
    if frame.empty:
        return frame, 0
    work = frame.copy()
    work["_id"] = work["承認番号"].where(work["承認番号"].ne(""), work["店舗名"])
    key = ["取引日", "_id", "通貨", "金額"]
    work["_n"] = work.groupby(["_file"] + key).cumcount()
    result = work.drop_duplicates(key + ["_n"]).drop(columns=["_id", "_n", "_file"])
    return result.reset_index(drop=True), len(frame) - len(result)


def normalize_csv_header(value):
    return re.sub(r"[\s　]+", "", str(value).strip().lstrip("\ufeff"))


def find_csv_column(columns, candidates):
    normalized = {normalize_csv_header(column): column for column in columns}
    for candidate in candidates:
        candidate_norm = normalize_csv_header(candidate)
        for name, original in normalized.items():
            if candidate_norm in name or name.endswith(candidate_norm):
                return original
    return None


def read_csv_safely(uploaded_file):
    content = uploaded_file.getvalue()
    last_error = None
    for encoding in ("utf-8-sig", "cp932", "shift_jis", "utf-16"):
        try:
            text = content.decode(encoding)
            sample = text[:65536]
            try:
                separator = csv.Sniffer().sniff(
                    sample, delimiters=",\t;"
                ).delimiter
            except csv.Error:
                separator = "\t" if "\t" in sample.splitlines()[0] else ","

            header_row = 0
            for index, line in enumerate(sample.splitlines()[:40]):
                if "取引日" in line and "摘要" in line:
                    header_row = index
                    break

            frame = pd.read_csv(
                io.StringIO(text),
                sep=separator,
                skiprows=header_row,
                skip_blank_lines=True,
                dtype=str,
            )
            frame.columns = [
                str(column).strip().lstrip("\ufeff")
                for column in frame.columns
            ]
            return frame
        except (UnicodeDecodeError, UnicodeError, pd.errors.ParserError, csv.Error, ValueError) as exc:
            last_error = exc
    raise ValueError(f"CSVを読み込めませんでした: {last_error}")


def read_tables(uploaded_file):
    """(シート名, 表) の一覧を返す。Excelは見出しのある全シートを読む。"""
    name = uploaded_file.name.lower()
    if not name.endswith((".xlsx", ".xls")):
        return [("", read_csv_safely(uploaded_file))]

    sheets = pd.read_excel(
        io.BytesIO(uploaded_file.getvalue()),
        sheet_name=None,
        header=None,
        dtype=str,
        engine="openpyxl" if name.endswith(".xlsx") else "xlrd",
    )
    tables = []
    for sheet_name, raw in sheets.items():
        for position in range(len(raw)):
            header = [cell_text(value) for value in raw.iloc[position]]
            joined = normalize_csv_header("".join(header))
            if "取引日" in joined and "摘要" in joined:
                table = raw.iloc[position + 1:].copy()
                table.columns = header
                tables.append((sheet_name, table.dropna(how="all")))
                break
    if not tables:
        raise ValueError("取引日・摘要を含むヘッダー行が見つかりません。")
    return tables


DEBIT_KIND = "Visaデビット"
DEBIT_RE = re.compile(r"デビット|DEBIT|VISA")
# 自分の口座内の移動。支出でも返金でもないため常に除く。
# 「円普通預金より振替(Visaデビット 01 …)」も含む。「口座振替」（引き落とし）は支払いなので除かない
INTERNAL_RE = re.compile(r"(?<!口座)振替|両替|定期預金|積立|利息|利子")
PAYMENT_RE = re.compile(r"振込|振り込み|送金|引落|引き落とし|引落し|口座振替")
INTERNAL_KIND = "口座内の移動"
TRANSFER_OUT = "振込・送金・引き落とし（出金）"
TRANSFER_IN = "振込・送金（入金）"


def ledger_kind(summary, note, amount):
    summary, note = normalize_text(summary), normalize_text(note)
    if INTERNAL_RE.search(summary):
        return INTERNAL_KIND
    # 「口座振替 ○○VISA」のようなカード代金の引き落としをデビットと誤認しない
    if PAYMENT_RE.search(summary) and "デビット" not in summary:
        return TRANSFER_IN if amount < 0 else TRANSFER_OUT
    if DEBIT_RE.search(f"{summary} {note}"):
        return DEBIT_KIND
    return re.sub(r"\d+", "#", summary)


def ledger_store_name(note, summary):
    for text in (note, summary):
        text = re.sub(r"承認番号\s*[:：]?|(?<!\d)\d{6}(?!\d)", " ", text)
        text = re.sub(r"(?:VISA\s*)?(?:デビット|DEBIT)(?:カード)?(?:\s*\d{2}(?!\d))?", " ", normalize_text(text))
        text = re.sub(r"\s+", " ", text).strip(" :-/　")
        if re.search(r"[^\W\d_]", text):
            return text
    return clean_store_name(summary)


def read_ledger(uploaded_file, digest):
    """普通預金取引履歴の全行を読む。支出にあたるかどうかはここでは決めない。"""
    records, warnings = [], []
    for sheet_name, frame in read_tables(uploaded_file):
        label = uploaded_file.name + (f"［{sheet_name}］" if sheet_name else "")
        found = {
            "取引日": find_csv_column(frame.columns, ["取引日"]),
            "摘要": find_csv_column(frame.columns, ["摘要"]),
            "預入額": find_csv_column(frame.columns, ["預入額"]),
            "引出額": find_csv_column(frame.columns, ["引出額", "払出額"]),
        }
        missing = [name for name, column in found.items() if column is None]
        if missing:
            warnings.append(f"{label}: 必要な列が見つかりません: " + "、".join(missing))
            continue
        note_column = find_csv_column(frame.columns, ["参考情報", "備考情報"])
        currency_column = find_csv_column(frame.columns, ["通貨"])

        unreadable = 0
        for _, row in frame.iterrows():
            summary = cell_text(row[found["摘要"]])
            payment_text = cell_text(row[found["引出額"]])
            deposit_text = cell_text(row[found["預入額"]])
            if not summary or not (payment_text or deposit_text):
                continue
            date = parse_date(row[found["取引日"]])
            payment = parse_amount(payment_text)
            deposit = parse_amount(deposit_text)
            currency = "JPY"
            if currency_column is not None:
                currency = normalize_text(cell_text(row[currency_column])).replace("円", "JPY")
            if (
                pd.isna(date)
                or (payment is None and deposit is None)
                or not re.fullmatch(r"[A-Z]{3}", currency)
            ):
                unreadable += 1
                continue
            note = cell_text(row[note_column]) if note_column is not None else ""
            text = normalize_text(f"{summary} {note}")
            amount = (payment or 0.0) - (deposit or 0.0)
            kind = ledger_kind(summary, note, amount)
            is_debit = kind == DEBIT_KIND
            approval = re.search(r"(?<!\d)\d{6}(?!\d)", text) if is_debit else None
            records.append({
                "取引日": date.normalize(),
                "店舗名": ledger_store_name(note, summary),
                "承認番号": approval.group(0) if approval else "",
                "通貨": currency,
                "引出額": payment or 0.0,
                "預入額": deposit or 0.0,
                "金額": amount,
                "摘要": summary,
                "種類": kind,
                "ファイル": label,
                "_file": f"{digest}:{sheet_name}",
            })
        if unreadable:
            warnings.append(
                f"{label}: 日付・通貨・金額を読み取れない {unreadable} 行を集計に含めていません"
            )
    return records, warnings


ADDED = "合計に追加"
MATCHED = "PDFと同じ取引"
COVERED = "PDFのある月（PDFに見つからず）"
UNSELECTED = "確認のみ（合計に入れない）"


def reconcile_ledger(ledger, pdf_frame):
    """普通預金の各行を、PDFとの二重計上にならないよう3種類に分ける。"""
    if pdf_frame.empty:
        return [ADDED] * len(ledger)
    pdf_rows = pdf_frame[["取引日", "承認番号", "通貨", "金額"]].to_dict("records")
    covered = {(f"{row['取引日']:%Y-%m}", row["通貨"]) for row in pdf_rows}
    used = set()
    statuses = []
    for row in ledger.to_dict("records"):
        best = None
        for index, pdf_row in enumerate(pdf_rows):
            if index in used or pdf_row["通貨"] != row["通貨"]:
                continue
            days = (row["取引日"] - pdf_row["取引日"]).days
            same_amount = abs(pdf_row["金額"] - row["金額"]) < 0.005
            same_approval = bool(row["承認番号"]) and row["承認番号"] == pdf_row["承認番号"]
            same_sign = pdf_row["金額"] * row["金額"] > 0
            if (same_amount and -3 <= days <= 10) or (
                same_approval and same_sign and abs(days) <= 30
            ):
                score = (not same_approval, not same_amount, abs(days))
                if best is None or score < best[0]:
                    best = (score, index)
        if best:
            used.add(best[1])
            statuses.append(MATCHED)
        elif (f"{row['取引日']:%Y-%m}", row["通貨"]) in covered:
            statuses.append(COVERED)
        else:
            statuses.append(ADDED)
    return statuses


def ledger_to_transactions(ledger, rules, source="普通預金履歴"):
    result = ledger[["取引日", "店舗名", "承認番号", "通貨", "金額", "ファイル"]].copy()
    for local, settled in (("現地通貨", "通貨"), ("現地金額", "金額")):
        result[local] = ledger[local] if local in ledger.columns else result[settled]
    result["カテゴリ"] = [classify_store(store, rules) for store in result["店舗名"]]
    result["区分"] = ["返金・キャンセル" if x < 0 else "支払い" for x in result["金額"]]
    result["ページ"] = None
    result["資料種別"] = source
    return result


# 旅行期間中でも旅行費用とみなさないカテゴリ（個別に手動で含めることは可能）
TRIP_AUTO_EXCLUDE = {"寮費", "サブスク・通信・生活費"}


def load_trips():
    if not TRIPS_FILE.exists():
        return {"trips": [], "overrides": {}}
    saved = json.loads(TRIPS_FILE.read_text(encoding="utf-8"))
    for trip in saved["trips"]:
        # 値だけの行はStreamlitが画面に表示してしまうため、変数に入れて確認する
        _ = trip["name"], pd.Timestamp(trip["start"]), pd.Timestamp(trip["end"])
    return {"trips": saved["trips"], "overrides": dict(saved["overrides"])}


def save_json(path, data):
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.replace(path)


def save_trips(config):
    save_json(TRIPS_FILE, config)


def load_id_set(path):
    """「集計しない」または「削除」にした取引IDの集合。"""
    if not path.exists():
        return set()
    saved = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(saved, list) or not all(isinstance(key, str) for key in saved):
        raise ValueError("形式が正しくありません")
    return set(saved)


MANUAL_PREFIX = "MANUAL-"
MANUAL_CURRENCIES = ["GBP", "EUR", "JPY", "USD", "CZK", "HUF", "SGD"]
OTHER_CURRENCY = "その他（右に入力）"


def make_manual_entry(entry_id, when, store, currency, amount, category):
    """入力を検証して保存用の形にする。不正なら ValueError。"""
    store = re.sub(r"\s+", " ", cell_text(store))
    currency = normalize_text(cell_text(currency))
    if when is None or pd.isna(when):
        raise ValueError("日付を入力してください。")
    if not store:
        raise ValueError("店舗名 / 内容を入力してください。")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("通貨はGBPのような英字3文字で入力してください。")
    if amount is None or pd.isna(amount) or round(float(amount), 2) == 0:
        raise ValueError("金額は0以外で入力してください。")
    return {
        "id": str(entry_id),
        "date": pd.Timestamp(when).strftime("%Y-%m-%d"),
        "store": store,
        "currency": currency,
        "amount": round(float(amount), 2),
        "category": category if category in CATEGORY_NAMES else "その他",
    }


def load_manual():
    if not MANUAL_FILE.exists():
        return []
    saved = json.loads(MANUAL_FILE.read_text(encoding="utf-8"))
    entries = [
        make_manual_entry(*(row[key] for key in ("id", "date", "store", "currency", "amount", "category")))
        for row in saved
    ]
    if len({entry["id"] for entry in entries}) != len(entries):
        raise ValueError("IDが重複しています")
    return entries


def manual_to_transactions(entries):
    return pd.DataFrame([
        {
            "取引日": pd.Timestamp(entry["date"]),
            "店舗名": entry["store"],
            "承認番号": MANUAL_PREFIX + entry["id"],
            "通貨": entry["currency"],
            "金額": entry["amount"],
            "現地通貨": entry["currency"],
            "現地金額": entry["amount"],
            "カテゴリ": entry["category"],
            "区分": "返金・キャンセル" if entry["amount"] < 0 else "支払い",
            "ファイル": "手動入力",
            "ページ": None,
            "資料種別": "手動入力",
        }
        for entry in entries
    ])


def is_manual(frame):
    return frame["承認番号"].astype(str).str.startswith(MANUAL_PREFIX)


def reclassify(frame, rules, edits):
    """店舗名で分類し直す。手動入力と、画面で個別に変えたカテゴリは保つ。"""
    return [
        category if manual else edits.get(key) or classify_store(store, rules)
        for key, store, category, manual in zip(
            transaction_ids(frame), frame["店舗名"], frame["カテゴリ"], is_manual(frame)
        )
    ]


def load_category_edits():
    if not CATEGORY_EDITS_FILE.exists():
        return {}
    saved = json.loads(CATEGORY_EDITS_FILE.read_text(encoding="utf-8"))
    if not isinstance(saved, dict):
        raise ValueError("形式が正しくありません")
    return {str(key): name for key, name in saved.items() if name in CATEGORY_NAMES}


class StoredFile:
    """保存済みの明細。アップロードされたファイルと同じように扱える。"""

    def __init__(self, path):
        self.path = path
        self.name = path.name.split("__", 1)[1]

    def getvalue(self):
        return self.path.read_bytes()


def stored_files(kind):
    folder = data_dir() / "files" / kind
    if not folder.exists():
        return []
    return [
        StoredFile(path)
        for path in sorted(folder.iterdir(), key=lambda path: path.name.split("__", 1)[-1])
        if path.is_file() and "__" in path.name and path.suffix != ".tmp"
    ]


def store_file(kind, digest, uploaded):
    folder = data_dir() / "files" / kind
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.glob(f"{digest[:32]}__*")):
        return
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", uploaded.name)[-100:]
    path = folder / f"{digest[:32]}__{name}"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(uploaded.getvalue())
    temporary.replace(path)


def load_view():
    """前回の表示設定。壊れていても集計には影響しないので初期状態に戻すだけにする。"""
    try:
        saved = json.loads(VIEW_FILE.read_text(encoding="utf-8"))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def restore_choice(name, options, default):
    """前回の値を初期値にしたウィジェットのキーを返す。選択肢が変わっても選択を保つ。"""
    key, options = f"view_{name}", list(options)
    if key not in st.session_state or st.session_state.get(f"{key}_options") != options:
        value = st.session_state.get(key, st.session_state.view.get(name, default))
        st.session_state[key] = value if value in options else default
        st.session_state[f"{key}_options"] = options
    return key


def restore_kinds(name, options, automatic):
    """複数選択版。初めて現れた種類のうち automatic にあるものは最初から選ぶ。"""
    key, options = f"view_{name}", sorted(options)
    view = st.session_state.view
    if key not in st.session_state or st.session_state.get(f"{key}_options") != options:
        chosen = st.session_state.get(key, view.get(name, []))
        known = view.get(f"{name}_known", [])
        st.session_state[key] = [
            option for option in options
            if option in chosen or (option == automatic and option not in known)
        ]
        st.session_state[f"{key}_options"] = options
        view[f"{name}_known"] = sorted({*known, *options})
    return key


def possible_duplicates(frame):
    """手動入力と通貨・金額が同じで、日付が7日以内の明細を探す。"""
    if frame.empty:
        return []
    manual_mask = is_manual(frame)
    others = frame[~manual_mask]
    found = []
    for row in frame[manual_mask].to_dict("records"):
        same = others[
            others["通貨"].eq(row["通貨"])
            & (others["金額"] - row["金額"]).abs().lt(0.005)
            & (others["取引日"] - row["取引日"]).abs().le(pd.Timedelta(days=7))
        ]
        if not same.empty:
            other = same.iloc[0]
            found.append(
                f"「{row['店舗名']}」({row['取引日']:%Y/%m/%d}) と "
                f"「{other['店舗名']}」({other['取引日']:%Y/%m/%d}・{other['資料種別']})"
            )
    return found


def load_period():
    """保存した集計期間 (有効か, 開始日, 終了日)。未設定や破損時は日付を None にする。"""
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))["period"]
        return (
            bool(saved["enabled"]),
            date.fromisoformat(saved["start"]),
            date.fromisoformat(saved["end"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False, None, None


WISE_CARD = "Wiseカード利用"
WISE_FUNDING_RE = re.compile(
    r"^(?:TRANSFER)?WISE(?![A-Z0-9])|^ワイズ|(?:振込|送金).*(?:(?<![A-Z])WISE(?![A-Z0-9])|ワイズ)"
)


def parse_wise_date(value):
    """Wiseの日付は「日-月-年」または「年-月-日 時刻」。月日を取り違えないよう明示的に読む。"""
    text = cell_text(value)
    match = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)", text)
    if match:
        year, month, day = match.groups()
    else:
        match = re.match(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?!\d)", text)
        if not match:
            return pd.NaT
        day, month, year = match.groups()
    try:
        return pd.Timestamp(int(year), int(month), int(day))
    except ValueError:
        return pd.NaT


def wise_kind(wise_id, description, amount, neutral=False):
    wise_id = wise_id.upper()
    if "CARD" in wise_id and "CASHBACK" not in wise_id:
        return WISE_CARD
    if neutral or "CONVERSION" in wise_id or re.match(r"CONVERTED\b", description.upper()):
        return "両替"
    if "TRANSFER" in wise_id:
        return "送金（出金）" if amount > 0 else "送金（入金）"
    return "その他（出金）" if amount > 0 else "その他（入金）"


def read_wise(uploaded_file, digest):
    """Wiseの残高明細・取引履歴CSVを読む。金額は支出がプラス、返金・入金がマイナス。"""
    frame = read_csv_safely(uploaded_file)
    columns = {re.sub(r"\s+", " ", str(c)).strip().lower(): c for c in frame.columns}
    statement = {"transferwise id", "date", "amount", "currency", "description"} <= columns.keys()
    history = {
        "id", "status", "direction", "created on", "source amount (after fees)",
        "source currency", "target amount (after fees)", "target currency",
    } <= columns.keys()
    if not statement and not history:
        raise ValueError(
            "Wiseの明細として認識できません。見つかった列: " + "、".join(map(str, frame.columns))
        )

    records, warnings = [], []
    unreadable = inactive = 0
    for _, row in frame.iterrows():
        def get(name):
            return cell_text(row[columns[name]]) if name in columns else ""

        if statement:
            wise_id, when, description = get("transferwise id"), get("date"), get("description")
            currency = get("currency").upper()
            signed = parse_amount(get("amount"))
            amount = None if signed is None else -signed
            issued = re.search(r"issued by (.+)$", description, flags=re.IGNORECASE)
            store = get("merchant") or (
                issued.group(1) if issued else get("payee name") or get("payer name") or description
            )
            neutral = False
            local_currency, local_amount = currency, amount
        else:
            wise_id, when = get("id"), get("created on")
            if get("status").upper() != "COMPLETED":
                inactive += 1
                continue
            direction = get("direction").upper()
            neutral = direction == "NEUTRAL"
            description = get("reference")
            if direction == "IN":
                currency = get("target currency").upper()
                received = parse_amount(get("target amount (after fees)"))
                amount = None if received is None else -abs(received)
                store = get("source name") or get("target name")
                if "CARD" in wise_id.upper():
                    store = get("target name") or store
            else:
                currency = get("source currency").upper()
                amount = parse_amount(get("source amount (after fees)"))
                if amount is not None and get("source fee currency").upper() in ("", currency):
                    amount += parse_amount(get("source fee amount")) or 0.0
                store = get("target name")
            local_currency, local_amount = currency, amount
            if direction == "OUT" and "CARD" in wise_id.upper():
                paid = parse_amount(get("target amount (after fees)"))
                if paid is not None and re.fullmatch(r"[A-Z]{3}", get("target currency").upper()):
                    local_currency, local_amount = get("target currency").upper(), paid
        if not wise_id and not when:
            continue
        when = parse_wise_date(when)
        if pd.isna(when) or amount is None or not re.fullmatch(r"[A-Z]{3}", currency):
            unreadable += 1
            continue
        number = re.findall(r"\d+", wise_id)
        records.append({
            "取引日": when,
            "店舗名": clean_store_name(store),
            "承認番号": f"WISE-{number[-1]}" if number else wise_id,
            "通貨": currency,
            "金額": amount,
            "現地通貨": local_currency,
            "現地金額": local_amount,
            "種類": wise_kind(wise_id, description, amount, neutral),
            "ファイル": uploaded_file.name,
            "_history": history and not statement,
            "_file": digest,
        })
    if unreadable:
        warnings.append(
            f"{uploaded_file.name}: 日付・通貨・金額を読み取れない {unreadable} 行を集計に含めていません"
        )
    if inactive:
        warnings.append(
            f"{uploaded_file.name}: 完了していない（キャンセル・返金済みなど）{inactive} 件を除きました"
        )
    return records, warnings


def combine_wise(records):
    """ファイル間の重複を除く。2形式に同じ取引があれば残高明細を優先する。"""
    frame = pd.DataFrame(records)
    if frame.empty:
        return frame, 0
    statement_ids = set(frame.loc[~frame["_history"], "承認番号"])
    kept = frame[~(frame["_history"] & frame["承認番号"].isin(statement_ids))]
    kept, _ = drop_cross_file_duplicates(kept.drop(columns="_history"))
    return kept, len(frame) - len(kept)


def transaction_ids(frame):
    """再読み込みしても変わらない取引ID。全く同じ取引は連番で区別する。"""
    base = [
        row["承認番号"]
        if str(row["承認番号"]).startswith(MANUAL_PREFIX)
        else f"{row['取引日']:%Y-%m-%d}|{row['承認番号'] or row['店舗名']}|{row['通貨']}|{row['金額']:.2f}"
        for row in frame.to_dict("records")
    ]
    seen = {}
    ids = []
    for key in base:
        seen[key] = seen.get(key, 0) + 1
        ids.append(f"{key}|{seen[key]}")
    return ids


def rows_key(prefix, ids):
    """表示行が変わったら編集状態を破棄させるウィジェットキー（別の行への誤適用を防ぐ）。"""
    return prefix + hashlib.sha256("\n".join(map(str, ids)).encode("utf-8")).hexdigest()[:16]


def auto_trip(row, trips):
    if row["カテゴリ"] in TRIP_AUTO_EXCLUDE:
        return ""
    for trip in trips:
        if pd.Timestamp(trip["start"]) <= row["取引日"] <= pd.Timestamp(trip["end"]):
            return trip["name"]
    return ""


def assign_trips(frame, config):
    result = frame.copy()
    result["取引ID"] = transaction_ids(result)
    result["自動判定"] = [auto_trip(row, config["trips"]) for row in result.to_dict("records")]
    result["旅行"] = [
        config["overrides"].get(key, auto)
        for key, auto in zip(result["取引ID"], result["自動判定"])
    ]
    return result


rules = load_rules()
if "view" not in st.session_state:
    st.session_state.view = load_view()
    st.session_state.saved_view = json.dumps(st.session_state.view, sort_keys=True)
view = st.session_state.view

category_edits_error = False
try:
    category_edits = load_category_edits()
except (OSError, ValueError) as exc:
    category_edits, category_edits_error = {}, True
    st.error(f"category_edits.json を読み込めません。個別に変えたカテゴリが反映されていません: {exc}")

if "pdf_transactions" not in st.session_state:
    st.session_state.pdf_transactions = pd.DataFrame()

st.title("ソニー銀行・Wise 支出アナライザー")
st.caption("アップロードされた明細はローカル環境内だけで処理されます。")

upload_round = st.session_state.setdefault("upload_round", 0)
pdf_files = st.sidebar.file_uploader(
    "Visaデビット明細 PDF",
    type=["pdf"],
    accept_multiple_files=True,
    key=f"pdf_upload_{upload_round}",
)
csv_files = st.sidebar.file_uploader(
    "普通預金取引履歴 CSV / Excel（PDFがない期間の補完）",
    type=["csv", "xlsx", "xls"],
    accept_multiple_files=True,
    key=f"csv_upload_{upload_round}",
)
wise_files = st.sidebar.file_uploader(
    "Wise 明細 CSV",
    type=["csv"],
    accept_multiple_files=True,
    key=f"wise_upload_{upload_round}",
)


def by_digest(files):
    return {hashlib.sha256(f.getvalue()).hexdigest(): f for f in files or []}


uploads = {
    "pdf": by_digest(pdf_files), "csv": by_digest(csv_files), "wise": by_digest(wise_files)
}
save_files = st.sidebar.checkbox(
    "読み込んだファイルを保存し、次回も自動で開く",
    key=restore_choice("save_files", [True, False], True),
    help=f"このPCの中だけに保存します: {data_dir()}",
)
view["save_files"] = save_files
if save_files:
    handled = st.session_state.setdefault("handled_uploads", set())
    new_uploads = [
        (kind, digest, uploaded)
        for kind, files in uploads.items()
        for digest, uploaded in files.items()
        if (kind, digest) not in handled
    ]
    if new_uploads:
        try:
            for kind, digest, uploaded in new_uploads:
                store_file(kind, digest, uploaded)
        except OSError as exc:
            st.sidebar.error(f"ファイルを保存できませんでした。今回だけ読み込みます: {exc}")
        else:
            handled.update((kind, digest) for kind, digest, _ in new_uploads)
            st.session_state.upload_round += 1  # 保存できたので入力欄は空に戻す
            st.session_state.stored_notice = len(new_uploads)
            st.rerun()
stored_notice = st.session_state.pop("stored_notice", 0)
if stored_notice:
    st.sidebar.success(f"{stored_notice}件のファイルを保存しました。次回も自動で開きます。")

try:
    stored = {kind: stored_files(kind) for kind in uploads}
    for kind, files in stored.items():
        uploads[kind] = {**by_digest(files), **uploads[kind]}
except OSError as exc:
    stored = {kind: [] for kind in uploads}
    st.error(f"保存済みのファイルを読み込めません。合計に入っていない明細があります: {exc}")
stored_paths = {
    str(file.path): file.name for files in stored.values() for file in files
}
if stored_paths:
    with st.sidebar.expander(f"保存済みのファイル（{len(stored_paths)}件）"):
        files_to_remove = st.multiselect(
            "アプリから外すファイル",
            list(stored_paths),
            format_func=lambda path: stored_paths[path],
        )
        if st.button("選んだファイルを外す", disabled=not files_to_remove):
            for path in files_to_remove:
                Path(path).unlink(missing_ok=True)
            st.session_state.handled_uploads = set()
            st.session_state.upload_round += 1
            st.rerun()
        st.caption("保存したコピーだけを消します。元のファイルは消えません。")

exclude_zero = st.sidebar.checkbox(
    "0円行（オーソリ等）を除外",
    key=restore_choice("exclude_zero", [True, False], True),
)
view["exclude_zero"] = exclude_zero

with st.sidebar.expander("分類ルール（categories.json）", expanded=False):
    edit_category = st.selectbox("カテゴリ", CATEGORY_NAMES[:-1])
    keywords_text = st.text_area(
        "キーワード（カンマまたは改行区切り）",
        value=", ".join(rules.get(edit_category, [])),
        height=180,
    )
    if st.button("分類ルールを保存"):
        rules[edit_category] = [
            item.strip()
            for item in re.split(r"[,\n]", keywords_text)
            if item.strip()
        ]
        save_rules(rules)
        st.cache_data.clear()
        if not st.session_state.pdf_transactions.empty:
            current = st.session_state.pdf_transactions
            current["カテゴリ"] = reclassify(current, rules, category_edits)
            st.session_state.pdf_transactions = current
        st.success("categories.jsonに保存しました")

pdf_contents = uploads["pdf"]
pdf_key = (tuple(pdf_contents), exclude_zero)
if pdf_key != st.session_state.get("pdf_source_key"):
    pdf_records, messages = [], []
    for digest, uploaded in pdf_contents.items():
        try:
            found, warnings = extract_pdf(uploaded, rules, exclude_zero)
            pdf_records.extend({**record, "_file": digest} for record in found)
            messages.extend(warnings)
            if not found:
                messages.append(f"{uploaded.name}: 取引を1件も抽出できませんでした")
        except Exception as exc:
            messages.append(f"{uploaded.name}: {exc}")
    frame, duplicates = drop_cross_file_duplicates(pd.DataFrame(pdf_records))
    if duplicates:
        messages.append(f"PDF間で重複していた {duplicates} 件を除外しました")
    st.session_state.pdf_rows = frame
    st.session_state.pdf_source_key = pdf_key
    st.session_state.pdf_messages = messages

csv_contents = uploads["csv"]
csv_key = tuple(csv_contents)
if csv_key != st.session_state.get("csv_source_key"):
    csv_records, messages = [], []
    for digest, uploaded in csv_contents.items():
        try:
            found, warnings = read_ledger(uploaded, digest)
            csv_records.extend(found)
            messages.extend(warnings)
        except Exception as exc:
            messages.append(f"{uploaded.name}: {exc}")
    frame, duplicates = drop_cross_file_duplicates(pd.DataFrame(csv_records))
    if duplicates:
        messages.append(f"普通預金履歴のファイル・シート間で重複していた {duplicates} 件を除外しました")
    st.session_state.csv_rows = frame
    st.session_state.csv_source_key = csv_key
    st.session_state.csv_messages = messages

wise_contents = uploads["wise"]
wise_key = tuple(wise_contents)
if wise_key != st.session_state.get("wise_source_key"):
    wise_records, messages = [], []
    for digest, uploaded in wise_contents.items():
        try:
            found, warnings = read_wise(uploaded, digest)
            wise_records.extend(found)
            messages.extend(warnings)
        except Exception as exc:
            messages.append(f"{uploaded.name}: {exc}")
    frame, duplicates = combine_wise(wise_records)
    if duplicates:
        messages.append(f"Wiseのファイル間で重複していた {duplicates} 件を除外しました")
    st.session_state.wise_rows = frame
    st.session_state.wise_source_key = wise_key
    st.session_state.wise_messages = messages

for message in (
    st.session_state.pdf_messages
    + st.session_state.csv_messages
    + st.session_state.wise_messages
):
    st.warning(message)

pdf_rows = st.session_state.pdf_rows
ledger = st.session_state.csv_rows
selected_kinds = []
include_covered = False
internal_count = 0
if not ledger.empty:
    is_internal = ledger["種類"].eq(INTERNAL_KIND)
    internal_count = int(is_internal.sum())
    ledger = ledger[~is_internal]
    kind_counts = ledger["種類"].value_counts()
    selected_kinds = st.sidebar.multiselect(
        "合計に入れる普通預金の取引",
        kind_counts.index.tolist(),
        key=restore_kinds("ledger_kinds", kind_counts.index, DEBIT_KIND),
        format_func=lambda kind: f"{kind}（{kind_counts[kind]}件）",
        help="寮費や学費を振込で払った場合は「振込・送金・引き落とし（出金）」も選んでください。"
        "自分の別口座への振込も含まれます。選ばない取引も「過去CSV」タブで確認できます。",
    )
    include_covered = st.sidebar.checkbox(
        "PDFのある月でも、PDFに見つからないデビット利用を合算する",
        key=restore_choice("include_covered", [True, False], False),
    )
    view["ledger_kinds"], view["include_covered"] = selected_kinds, include_covered
    if DEBIT_KIND not in kind_counts.index and not selected_kinds:
        st.warning(
            f"普通預金履歴を {len(ledger)} 件読み込みましたが、Visaデビットと分かる行がありません。"
            "サイドバーの「合計に入れる普通預金の取引」から、支出にあたるものを選んでください。"
        )
    ledger = ledger.sort_values("取引日")
    if exclude_zero:
        ledger = ledger[ledger["金額"].ne(0)]
    ledger = ledger.reset_index(drop=True)
    is_selected = ledger["種類"].isin(selected_kinds)
    # 振込・送金はVisaデビットのPDFに載らないため、PDFとの重複判定をしない
    is_transfer = ledger["種類"].isin([TRANSFER_OUT, TRANSFER_IN])
    ledger["扱い"] = UNSELECTED
    ledger.loc[is_selected & is_transfer, "扱い"] = ADDED
    to_reconcile = is_selected & ~is_transfer
    if to_reconcile.any():
        ledger.loc[to_reconcile, "扱い"] = reconcile_ledger(ledger[to_reconcile], pdf_rows)
    if include_covered:
        ledger["扱い"] = ledger["扱い"].replace(COVERED, ADDED)

wise_rows = st.session_state.wise_rows
wise_kinds = []
exclude_funding = False
if not wise_rows.empty:
    wise_counts = wise_rows["種類"].value_counts()
    wise_kinds = st.sidebar.multiselect(
        "支出として数えるWiseの取引",
        wise_counts.index.tolist(),
        key=restore_kinds("wise_kinds", wise_counts.index, WISE_CARD),
        format_func=lambda kind: f"{kind}（{wise_counts[kind]}件）",
        help="家賃などをWiseの送金で払った場合は「送金（出金）」も選んでください。自分の口座への送金も含まれます。",
    )
    exclude_funding = st.sidebar.checkbox(
        "ソニー銀行からWiseへの入金を支出に数えない",
        key=restore_choice("exclude_funding", [True, False], True),
        help="入金とWiseでの支払いの二重計上を防ぎます。",
    )
    view["wise_kinds"], view["exclude_funding"] = wise_kinds, exclude_funding
    if not wise_kinds:
        st.warning(
            f"Wiseの取引を {len(wise_rows)} 件読み込みましたが、支出として数える種類が選ばれていません。"
            "サイドバーの「支出として数えるWiseの取引」で選んでください。"
        )

manual_error = False
try:
    manual_entries = load_manual()
except (OSError, ValueError, KeyError, TypeError) as exc:
    manual_entries, manual_error = [], True
    st.error(
        f"manual_expenses.json を読み込めません。手動入力は合計に入っていません: {exc}"
    )

combined_key = (
    json.dumps(manual_entries), pdf_key, csv_key, tuple(sorted(selected_kinds)), include_covered,
    wise_key, tuple(sorted(wise_kinds)), exclude_funding,
)
if combined_key != st.session_state.get("combined_key"):
    parts = [] if pdf_rows.empty else [pdf_rows]
    if not ledger.empty and ledger["扱い"].eq(ADDED).any():
        parts.append(ledger_to_transactions(ledger[ledger["扱い"].eq(ADDED)], rules))
    funding_count = 0
    if exclude_funding:
        for index, part in enumerate(parts):
            is_funding = part["店舗名"].map(
                lambda store: WISE_FUNDING_RE.search(normalize_text(store)) is not None
            ).astype(bool)
            funding_count += int(is_funding.sum())
            parts[index] = part[~is_funding]
    st.session_state.funding_count = funding_count
    wise_selected = wise_rows[wise_rows["種類"].isin(wise_kinds)] if wise_kinds else wise_rows.iloc[:0]
    if exclude_zero and not wise_selected.empty:
        wise_selected = wise_selected[wise_selected["金額"].ne(0)]
    if not wise_selected.empty:
        parts.append(ledger_to_transactions(wise_selected, rules, "Wise"))
    if manual_entries:
        parts.append(manual_to_transactions(manual_entries))
    parts = [part for part in parts if not part.empty]
    combined = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if not combined.empty:
        combined["カテゴリ"] = reclassify(combined, rules, category_edits)
    st.session_state.pdf_transactions = combined
    st.session_state.combined_key = combined_key

if st.session_state.funding_count:
    st.info(f"ソニー銀行からWiseへの入金 {st.session_state.funding_count} 件を、二重計上を防ぐため支出から除いています。")

df = st.session_state.pdf_transactions
if df.empty:
    st.info("VisaデビットPDF、普通預金取引履歴、またはWiseの明細をサイドバーからアップロードしてください。「✏️ 明細・編集」タブから手動でも追加できます。")
    df = pd.DataFrame({
        "取引日": pd.Series(dtype="datetime64[ns]"),
        "店舗名": pd.Series(dtype="object"),
        "承認番号": pd.Series(dtype="object"),
        "通貨": pd.Series(dtype="object"),
        "金額": pd.Series(dtype="float64"),
        "カテゴリ": pd.Series(dtype="object"),
        "区分": pd.Series(dtype="object"),
        "ファイル": pd.Series(dtype="object"),
        "ページ": pd.Series(dtype="object"),
        "資料種別": pd.Series(dtype="object"),
    })

detected_currencies = sorted(df["通貨"].dropna().unique().tolist())
detected_currencies = [currency for currency in detected_currencies if currency]

st.sidebar.subheader("外貨の日本円換算レート")
rates = {"JPY": 1.0}
for currency in detected_currencies:
    if currency == "JPY":
        continue
    if f"rate_{currency}" not in st.session_state:
        try:
            saved_rate = float(view["rates"][currency])
        except (KeyError, TypeError, ValueError):
            saved_rate = DEFAULT_JPY_RATES.get(currency, 100.0)
        st.session_state[f"rate_{currency}"] = max(saved_rate, 0.0)
    rates[currency] = st.sidebar.number_input(
        f"1 {currency} = 円",
        min_value=0.0,
        step=0.1,
        key=f"rate_{currency}",
    )
    if currency not in DEFAULT_JPY_RATES and rates[currency] == 100.0:
        st.sidebar.warning(f"{currency} は仮の100円で換算しています。実際のレートを入力してください。")
if not isinstance(view.get("rates"), dict):
    view["rates"] = {}
view["rates"].update({currency: rate for currency, rate in rates.items() if currency != "JPY"})

df = df.copy()
df["日本円換算額"] = df.apply(
    lambda row: float(row["金額"]) * float(rates.get(row["通貨"], 1.0)),
    axis=1,
)
df["支出額"] = df["金額"]
df["年月"] = pd.to_datetime(df["取引日"], errors="coerce").dt.strftime("%Y-%m")
st.session_state.pdf_transactions = df

# full_df は読み込んだ全明細、df は集計期間内だけ（行番号は共通）
full_df = df
if not full_df.empty:
    period_enabled, saved_start, saved_end = load_period()
    use_period = st.checkbox(
        "集計する期間を指定する",
        value=period_enabled,
        help="留学期間などを指定すると、期間外の明細を合計・グラフ・ランキングから除きます。設定は次回も使われます。",
    )
    if use_period:
        st.session_state.setdefault("period_start", saved_start or full_df["取引日"].min().date())
        st.session_state.setdefault("period_end", saved_end or full_df["取引日"].max().date())
        limits = {"min_value": date(2000, 1, 1), "max_value": date(2100, 12, 31)}
        period_left, period_right = st.columns(2)
        period_start = period_left.date_input(
            "集計の開始日", key="period_start", format="YYYY/MM/DD", **limits
        )
        period_end = period_right.date_input(
            "集計の終了日", key="period_end", format="YYYY/MM/DD", **limits
        )
        if period_end < period_start:
            st.error("集計の終了日は開始日以降にしてください。")
            st.stop()
        df = full_df[
            full_df["取引日"].between(pd.Timestamp(period_start), pd.Timestamp(period_end))
        ].copy()
        outside = full_df.drop(df.index)
        st.caption(
            f"期間外の {len(outside):,}件（¥{outside['日本円換算額'].sum():,.0f}）を集計から除いています。"
        )
        if (True, period_start, period_end) != (period_enabled, saved_start, saved_end):
            save_json(SETTINGS_FILE, {"period": {
                "enabled": True,
                "start": period_start.isoformat(),
                "end": period_end.isoformat(),
            }})
    elif period_enabled:
        save_json(SETTINGS_FILE, {"period": {
            "enabled": False,
            "start": saved_start.isoformat(),
            "end": saved_end.isoformat(),
        }})

# visible_df は「集計しない」を含む期間内の明細（編集表用）、df は実際に集計する明細
excluded_error = False
try:
    excluded_ids = load_id_set(EXCLUDED_FILE)
except (OSError, ValueError) as exc:
    excluded_ids, excluded_error = set(), True
    st.error(
        f"excluded.json を読み込めません。「集計しない」の設定が反映されていない合計です: {exc}"
    )
transaction_id = pd.Series(transaction_ids(full_df), index=full_df.index, dtype="object")
deleted_error = False
try:
    deleted_ids = load_id_set(DELETED_FILE)
except (OSError, ValueError) as exc:
    deleted_ids, deleted_error = set(), True
    st.error(f"deleted.json を読み込めません。削除した明細が合計に戻っています: {exc}")
is_unselected = transaction_id.isin(excluded_ids).astype(bool)
is_deleted = transaction_id.isin(deleted_ids).astype(bool)
is_excluded = is_unselected | is_deleted
visible_df = df[~is_deleted.loc[df.index]]
excluded_rows = visible_df[is_unselected.loc[visible_df.index]]
df = visible_df[~is_unselected.loc[visible_df.index]].copy()
if not excluded_rows.empty:
    st.caption(
        f"「集計しない」にした {len(excluded_rows):,}件（¥{excluded_rows['日本円換算額'].sum():,.0f}）を集計から除いています。"
    )

top_left, top_right = st.columns([2, 1])
with top_left:
    available_months = ["全期間"] + sorted(
        visible_df["年月"].dropna().unique().tolist(),
        reverse=True,
    )
    selected_month = st.selectbox(
        "対象月",
        available_months,
        format_func=lambda month: "全期間" if month == "全期間" else f"{month[:4]}年{month[5:]}月",
        key=restore_choice("month", available_months, "全期間"),
    )
with top_right:
    currency_options = ["全通貨（日本円換算合算）"] + detected_currencies
    preferred_currency = "全通貨（日本円換算合算）"
    selected_currency = st.selectbox(
        "通貨",
        currency_options,
        key=restore_choice("currency", currency_options, preferred_currency),
    )
if not full_df.empty:  # 明細がないときの初期値で、前回の選択を上書きしない
    view["month"], view["currency"] = selected_month, selected_currency

month_filtered = df.copy()
if selected_month != "全期間":
    month_filtered = month_filtered[month_filtered["年月"].eq(selected_month)]
all_currencies = selected_currency == "全通貨（日本円換算合算）"
value_column = "日本円換算額" if all_currencies else "支出額"
if not all_currencies:
    month_filtered = month_filtered[month_filtered["通貨"].eq(selected_currency)].copy()
current_spend = month_filtered[value_column].sum()
current_jpy = month_filtered["日本円換算額"].sum()

month_change_text = None
if selected_month != "全期間":
    previous_month = (
        pd.to_datetime(selected_month + "-01") - pd.DateOffset(months=1)
    ).strftime("%Y-%m")
    previous_df = df[df["年月"].eq(previous_month)]
    if not all_currencies:
        previous_df = previous_df[previous_df["通貨"].eq(selected_currency)]
    previous_spend = previous_df[value_column].sum()  # current_spend と同じ単位
    if previous_spend > 0:
        month_change_text = f"{(current_spend / previous_spend - 1) * 100:+.1f}%"

currency_symbol = {
    "JPY": "¥", "GBP": "£", "EUR": "€", "USD": "$",
}.get(selected_currency, "")

metric1, metric2, metric3 = st.columns(3)
if selected_currency == "全通貨（日本円換算合算）":
    metric1.metric("合計支出（全通貨・円換算）", f"¥{current_spend:,.0f}",
                   month_change_text, delta_color="inverse")
    metric2.metric("円換算合計", f"¥{current_jpy:,.0f}")
else:
    metric1.metric(
        f"合計支出（{selected_currency}）",
        format_currency(current_spend, selected_currency),
        month_change_text,
        delta_color="inverse",
    )
    metric2.metric("日本円換算", f"¥{current_jpy:,.0f}")
metric3.metric("利用件数", f"{len(month_filtered):,}件")
local_total_text = local_amount_text(month_filtered)
# 通貨を選んでいて、上の合計と同じ金額になるときは繰り返さない
if local_total_text and (
    all_currencies or local_total_text != format_currency(current_spend, selected_currency)
):
    st.markdown(f"**現地通貨での合計**　{local_total_text}".replace("$", "\\$"))

TAB_LABELS = ["🏠 ホーム", "📈 月別推移", "✈️ 旅行", "🏪 お店ランキング", "✏️ 明細・編集", "📄 過去CSV（補完用）"]
tab_options = {}
if "on_change" in inspect.signature(st.tabs).parameters:  # 開いていたタブを覚えられる版のみ
    first_tab = st.session_state.setdefault("first_tab", view.get("tab"))
    tab_options = {
        "default": first_tab if first_tab in TAB_LABELS else TAB_LABELS[0],
        "key": "main_tabs",
        "on_change": "rerun",
    }
main_tabs = st.tabs(TAB_LABELS, **tab_options)
if tab_options:
    view["tab"] = next(
        (label for label, tab in zip(TAB_LABELS, main_tabs) if tab.open), view.get("tab")
    )
home_tab, trend_tab, trip_tab, ranking_tab, editor_tab, csv_tab = main_tabs

with home_tab:
    if selected_currency == "全通貨（日本円換算合算）":
        category_summary = (
            month_filtered.groupby("カテゴリ", as_index=False)
            .agg(
                件数=("カテゴリ", "size"),
                日本円換算額=("日本円換算額", "sum"),
            )
            .sort_values("日本円換算額", ascending=False)
        )
        category_summary["支出額"] = category_summary["日本円換算額"]
    else:
        category_summary = (
            month_filtered.groupby("カテゴリ", as_index=False)
            .agg(
                件数=("カテゴリ", "size"),
                支出額=("支出額", "sum"),
            )
            .sort_values("支出額", ascending=False)
        )
        category_summary["日本円換算額"] = (
            category_summary["支出額"] * rates.get(selected_currency, 1.0)
        )

    left, right = st.columns([1.15, 1])
    with left:
        st.subheader("カテゴリ別支出")
        if category_summary.empty:
            st.info("表示できる支出がありません。")
        else:
            fig = px.pie(
                category_summary,
                names="カテゴリ",
                values=category_summary["支出額"].clip(lower=0),
                hole=0.58,
                color="カテゴリ",
                color_discrete_map={
                    category: CATEGORY_THEME[category][1]
                    for category in CATEGORY_NAMES
                },
            )
            fig.update_traces(
                texttemplate="%{percent}",
                hovertemplate=(
                    "%{label}<br>¥%{value:,.0f}<extra></extra>"
                    if selected_currency == "全通貨（日本円換算合算）"
                    else "%{label}<br>" + selected_currency + "=%{value:,.2f}<extra></extra>"
                ),
            )
            fig.update_layout(showlegend=False)
            st.plotly_chart(fig, use_container_width=True)
    with right:
        st.subheader("カテゴリ内訳")
        st.caption("カテゴリをクリックすると明細が開きます。")
        total = category_summary["支出額"].sum()
        for _, row in category_summary.iterrows():
            category = row["カテゴリ"]
            icon, _ = CATEGORY_THEME[category]
            share = row["支出額"] / total * 100 if total else 0
            if selected_currency == "全通貨（日本円換算合算）":
                amount_text = f"¥{row['支出額']:,.0f}"
            else:
                amount_text = format_currency(row["支出額"], selected_currency)
            yen_text = "" if all_currencies else f"¥{row['日本円換算額']:,.0f}, "
            # "$" が数式として解釈されないようにエスケープする
            label = f"{icon} **{category}**  {amount_text} ({yen_text}{share:.1f}%)"
            with st.expander(label.replace("$", "\\$")):
                details = month_filtered[month_filtered["カテゴリ"].eq(category)]
                st.markdown(
                    f"**現地通貨での合計**　{local_amount_text(details)}".replace("$", "\\$")
                )
                st.caption(f"{len(details):,}件・新しい順（列名をクリックすると並べ替え）")
                st.dataframe(
                    details.sort_values("取引日", ascending=False)[
                        ["取引日", "店舗名", "通貨", "金額", "日本円換算額"]
                    ],
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "取引日": st.column_config.DateColumn("日付", format="YYYY/MM/DD"),
                        "金額": st.column_config.NumberColumn("金額", format="%.2f"),
                        "日本円換算額": st.column_config.NumberColumn("円換算", format="¥%.0f"),
                    },
                )

with trend_tab:
    st.subheader("月別支出")
    trend_mode = st.radio(
        "表示形式",
        ["合計", "カテゴリ別積み上げ"],
        horizontal=True,
        key=restore_choice("trend_mode", ["合計", "カテゴリ別積み上げ"], "合計"),
    )
    view["trend_mode"] = trend_mode
    trend_df = (
        df.copy()
        if selected_currency == "全通貨（日本円換算合算）"
        else df[df["通貨"].eq(selected_currency)].copy()
    )
    if selected_currency == "全通貨（日本円換算合算）":
        trend_df["支出額"] = trend_df["日本円換算額"]
    monthly_local = {
        month: local_amount_text(rows) for month, rows in trend_df.groupby("年月")
    }
    if trend_df.empty:
        st.info("選択通貨の取引がありません。")
    elif trend_mode == "合計":
        monthly = (
            trend_df.groupby("年月", as_index=False)
            .agg(
                支出額=("支出額", "sum"),
                利用件数=("年月", "size"),
            )
            .sort_values("年月")
        )
        fig = px.bar(
            monthly,
            x="年月",
            y="支出額",
            text_auto=".2f",
        )
        fig.update_layout(
            yaxis_title=(
                "JPY"
                if selected_currency == "全通貨（日本円換算合算）"
                else selected_currency
            )
        )
        st.plotly_chart(fig, use_container_width=True)
        monthly["日本円換算"] = (
            monthly["支出額"] * rates.get(selected_currency, 1.0)
        )
        monthly["現地通貨での合計"] = monthly["年月"].map(monthly_local)
        st.dataframe(monthly, use_container_width=True, hide_index=True)
    else:
        monthly_category = (
            trend_df.groupby(["年月", "カテゴリ"], as_index=False)
            .agg(支出額=("支出額", "sum"))
        )
        fig = px.bar(
            monthly_category,
            x="年月",
            y="支出額",
            color="カテゴリ",
            barmode="stack",
            color_discrete_map={
                category: CATEGORY_THEME[category][1]
                for category in CATEGORY_NAMES
            },
        )
        fig.update_layout(
            yaxis_title=(
                "JPY"
                if selected_currency == "全通貨（日本円換算合算）"
                else selected_currency
            )
        )
        st.plotly_chart(fig, use_container_width=True)
        st.dataframe(
            pd.DataFrame({
                "年月": list(monthly_local),
                "現地通貨での合計": list(monthly_local.values()),
            }),
            use_container_width=True,
            hide_index=True,
        )

with trip_tab:
    st.subheader("旅行ごとの支出")
    st.caption(
        "画面上部の「集計する期間」「対象月」「通貨」に関係なく、読み込んだ全明細を日本円換算で集計します。"
        "期間内の支出は自動で入ります（寮費とサブスク・通信・生活費、「集計しない」明細、削除した明細は除く）。"
    )
    try:
        trip_config = load_trips()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        trip_config = None
        st.error(f"trips.json を読み込めません。上書きを防ぐため旅行機能を停止しています: {exc}")

    if trip_config is not None:
        trips = trip_config["trips"]
        with st.expander("旅行を追加", expanded=not trips):
            with st.form("add_trip"):
                trip_name = st.text_input("旅行名", placeholder="夏の旅行")
                start_column, end_column = st.columns(2)
                trip_start = start_column.date_input("開始日", format="YYYY/MM/DD")
                trip_end = end_column.date_input("終了日", format="YYYY/MM/DD")
                add_trip = st.form_submit_button("追加")
            if add_trip:
                trip_name = trip_name.strip()
                overlapping = [
                    trip["name"] for trip in trips
                    if trip["start"] <= trip_end.isoformat()
                    and trip_start.isoformat() <= trip["end"]
                ]
                if not trip_name:
                    st.error("旅行名を入力してください。")
                elif trip_end < trip_start:
                    st.error("終了日は開始日以降にしてください。")
                elif trip_name in [trip["name"] for trip in trips]:
                    st.error("同じ名前の旅行があります。")
                elif overlapping:
                    st.error("期間が重なっています: " + "、".join(overlapping))
                else:
                    trips.append({
                        "name": trip_name,
                        "start": trip_start.isoformat(),
                        "end": trip_end.isoformat(),
                    })
                    trips.sort(key=lambda trip: trip["start"])
                    save_trips(trip_config)
                    st.rerun()

        if not trips:
            st.info("旅行名と期間を追加すると、ここに支出が表示されます。")
        elif full_df.empty:
            st.info("明細をアップロードすると、旅行ごとの支出が表示されます。")
        else:
            trip_df = assign_trips(full_df, trip_config)[~is_excluded]
            summary_rows = []
            for trip in trips:
                rows = trip_df[trip_df["旅行"].eq(trip["name"])]
                in_period = rows["取引日"].between(
                    pd.Timestamp(trip["start"]), pd.Timestamp(trip["end"])
                )
                days = (pd.Timestamp(trip["end"]) - pd.Timestamp(trip["start"])).days + 1
                total = rows["日本円換算額"].sum()
                summary_rows.append({
                    "旅行": trip["name"],
                    "期間": f"{trip['start']} 〜 {trip['end']}".replace("-", "/"),
                    "日数": days,
                    "合計": total,
                    "現地通貨での合計": local_amount_text(rows),
                    "期間中": rows.loc[in_period, "日本円換算額"].sum(),
                    "期間外（予約など）": rows.loc[~in_period, "日本円換算額"].sum(),
                    "1日あたり": total / days,
                    "件数": len(rows),
                })
            trip_summary = pd.DataFrame(summary_rows)
            st.dataframe(
                trip_summary,
                use_container_width=True,
                hide_index=True,
                column_config={
                    name: st.column_config.NumberColumn(name, format="¥%.0f")
                    for name in ("合計", "期間中", "期間外（予約など）", "1日あたり")
                },
            )

            trip_names = trip_summary["旅行"].tolist()
            selected_trip = st.selectbox(
                "旅行を選択", trip_names, key=restore_choice("trip", trip_names, trip_names[0])
            )
            view["trip"] = selected_trip
            selected_rows = trip_df[trip_df["旅行"].eq(selected_trip)]
            selected_summary = trip_summary[trip_summary["旅行"].eq(selected_trip)].iloc[0]
            total_column, daily_column, count_column = st.columns(3)
            total_column.metric("旅行の合計（円換算）", f"¥{selected_summary['合計']:,.0f}")
            daily_column.metric("1日あたり", f"¥{selected_summary['1日あたり']:,.0f}")
            count_column.metric("旅行の件数", f"{len(selected_rows):,}件")

            if not selected_rows.empty:
                st.markdown(
                    f"**現地通貨での合計**　{local_amount_text(selected_rows)}".replace("$", "\\$")
                )
                category_column, currency_column_view = st.columns(2)
                with category_column:
                    st.markdown("**カテゴリ別**")
                    trip_categories = pd.DataFrame([
                        {
                            "カテゴリ": category,
                            "件数": len(rows),
                            "現地通貨": local_amount_text(rows),
                            "円換算": rows["日本円換算額"].sum(),
                        }
                        for category, rows in selected_rows.groupby("カテゴリ")
                    ])
                    st.dataframe(
                        trip_categories.sort_values("円換算", ascending=False),
                        use_container_width=True,
                        hide_index=True,
                        column_config={
                            "円換算": st.column_config.NumberColumn("円換算", format="¥%.0f")
                        },
                    )
                with currency_column_view:
                    st.markdown("**通貨別**")
                    st.dataframe(
                        selected_rows.groupby("通貨", as_index=False)
                        .agg(件数=("金額", "size"), 金額=("金額", "sum"), 円換算=("日本円換算額", "sum")),
                        use_container_width=True,
                        hide_index=True,
                        column_config={
                            "金額": st.column_config.NumberColumn("金額", format="%.2f"),
                            "円換算": st.column_config.NumberColumn("円換算", format="¥%.0f"),
                        },
                    )

            st.markdown("**明細の追加・除外**")
            trip_view = st.radio(
                "表示する明細",
                ["この旅行の明細", "それ以外の明細（事前予約などを追加）"],
                horizontal=True,
            )
            in_trip = trip_view == "この旅行の明細"
            candidates = trip_df[trip_df["旅行"].eq(selected_trip) == in_trip].sort_values(
                "取引日", ascending=in_trip
            )
            if candidates.empty:
                st.info("該当する明細はありません。")
            else:
                trip_table = pd.DataFrame({
                    "含める": in_trip,
                    "日付": candidates["取引日"].dt.strftime("%Y/%m/%d"),
                    "店舗名": candidates["店舗名"],
                    "通貨": candidates["通貨"],
                    "金額": candidates["金額"],
                    "円換算": candidates["日本円換算額"],
                    "カテゴリ": candidates["カテゴリ"],
                    "現在の旅行": candidates["旅行"],
                })
                edited_trip = st.data_editor(
                    trip_table,
                    use_container_width=True,
                    hide_index=True,
                    num_rows="fixed",
                    disabled=[column for column in trip_table.columns if column != "含める"],
                    column_config={
                        "金額": st.column_config.NumberColumn("金額", format="%.2f"),
                        "円換算": st.column_config.NumberColumn("円換算", format="¥%.0f"),
                    },
                    key=rows_key(f"trip_editor_{selected_trip}_{in_trip}_", candidates["取引ID"]),
                )
                if st.button("明細の変更を保存"):
                    for key, automatic, included in zip(
                        candidates["取引ID"], candidates["自動判定"], edited_trip["含める"]
                    ):
                        if bool(included) == in_trip:
                            continue
                        target = selected_trip if included else ""
                        if target == automatic:
                            trip_config["overrides"].pop(key, None)
                        else:
                            trip_config["overrides"][key] = target
                    save_trips(trip_config)
                    st.rerun()

        if trips:
            with st.expander("旅行を削除"):
                delete_name = st.selectbox(
                    "削除する旅行", [trip["name"] for trip in trips], key="delete_trip_name"
                )
                st.caption("旅行の設定だけを削除します。明細は消えません。")
                if st.button("この旅行を削除"):
                    trip_config["trips"] = [t for t in trips if t["name"] != delete_name]
                    trip_config["overrides"] = {
                        key: name for key, name in trip_config["overrides"].items()
                        if name != delete_name
                    }
                    save_trips(trip_config)
                    st.rerun()

with ranking_tab:
    ranking_category = st.selectbox(
        "ランキングのカテゴリ",
        ["すべてのカテゴリ"] + CATEGORY_NAMES,
        format_func=lambda name: f"{CATEGORY_THEME[name][0]} {name}" if name in CATEGORY_THEME else name,
        key=restore_choice("ranking_category", ["すべてのカテゴリ"] + CATEGORY_NAMES, "すべてのカテゴリ"),
    )
    view["ranking_category"] = ranking_category
    ranking_source = month_filtered
    if ranking_category != "すべてのカテゴリ":
        ranking_source = month_filtered[month_filtered["カテゴリ"].eq(ranking_category)]
    ranking_total = ranking_source[value_column].sum()
    ranking_total_text = format_currency(
        ranking_total, "JPY" if all_currencies else selected_currency
    ).replace("$", "\\$")
    st.caption(
        f"{ranking_source['店舗名'].nunique():,}店・{len(ranking_source):,}件・合計 {ranking_total_text}"
    )
    if ranking_source.empty:
        st.info("この条件に当てはまる明細はありません。")

    store_summary = pd.DataFrame(
        [
            {
                "店舗名": store,
                "利用回数": len(rows),
                "利用金額": local_amount_text(rows),
                "日本円換算": rows["日本円換算額"].sum(),
            }
            for store, rows in ranking_source.groupby("店舗名")
        ],
        columns=["店舗名", "利用回数", "利用金額", "日本円換算"],
    )
    ranking_columns = {
        "利用金額": st.column_config.TextColumn("利用金額（現地通貨）"),
        "日本円換算": st.column_config.NumberColumn("日本円換算", format="¥%.0f"),
    }

    amount_tab, count_tab = st.tabs(["利用金額TOP10", "利用回数TOP10"])
    with amount_tab:
        st.dataframe(
            store_summary.sort_values("日本円換算", ascending=False).head(10),
            use_container_width=True,
            hide_index=True,
            column_config=ranking_columns,
        )
    with count_tab:
        st.dataframe(
            store_summary.sort_values(["利用回数", "日本円換算"], ascending=False).head(10),
            use_container_width=True,
            hide_index=True,
            column_config=ranking_columns,
        )

with editor_tab:
    if manual_error:
        st.info("手動入力は、manual_expenses.json を直すまで使えません（上書きを防ぐため停止しています）。")
    else:
        form_number = st.session_state.setdefault("manual_form_number", 0)
        with st.expander("➕ 手動で支出を追加", expanded=False):
            with st.form(f"manual_form_{form_number}"):
                manual_left, manual_right = st.columns(2)
                manual_date = manual_left.date_input(
                    "支払日", format="YYYY/MM/DD",
                    min_value=date(2000, 1, 1), max_value=date(2100, 12, 31),
                )
                manual_store = manual_right.text_input(
                    "店舗名 / 内容", placeholder="寮費 10月分"
                )
                manual_currency = manual_left.selectbox(
                    "支払った通貨", MANUAL_CURRENCIES + [OTHER_CURRENCY]
                )
                manual_other = manual_right.text_input(
                    "その他の通貨コード", placeholder="CHF", max_chars=3
                )
                manual_amount = manual_left.number_input(
                    "金額（返金はマイナス）", value=None, step=1.0, format="%.2f"
                )
                manual_category = manual_right.selectbox(
                    "支出のカテゴリ",
                    CATEGORY_NAMES,
                    index=CATEGORY_NAMES.index("寮費"),
                    format_func=lambda name: f"{CATEGORY_THEME[name][0]} {name}",
                )
                manual_submitted = st.form_submit_button("支出を追加")
            if manual_submitted:
                try:
                    entry = make_manual_entry(
                        uuid.uuid4().hex,
                        manual_date,
                        manual_store,
                        manual_other if manual_currency == OTHER_CURRENCY else manual_currency,
                        manual_amount,
                        manual_category,
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    save_json(MANUAL_FILE, manual_entries + [entry])
                    st.session_state.manual_added = entry
                    st.session_state.manual_form_number += 1  # 入力欄を空に戻す
                    st.rerun()

        added = st.session_state.pop("manual_added", None)
        if added:
            added_text = format_currency(added["amount"], added["currency"]).replace("$", "\\$")
            st.success(f"「{added['store']}」{added_text} を追加しました。")
            if not df["承認番号"].eq(MANUAL_PREFIX + added["id"]).any():
                st.warning("「集計する期間」の外の日付なので、今の合計には入っていません。")

        duplicates_found = possible_duplicates(full_df[~is_excluded])
        if duplicates_found:
            st.warning(
                "手動入力と同じ金額の明細があります。同じ支払いなら、どちらかを削除するか"
                "「集計しない」にしてください。\n\n- " + "\n- ".join(duplicates_found).replace("$", "\\$")
            )

        # 表から削除した手動入力はここにも出さず、保存時はそのまま残す（元に戻せるように）
        hidden_manual = [e for e in manual_entries if f"{MANUAL_PREFIX}{e['id']}|1" in deleted_ids]
        active_manual = [e for e in manual_entries if e not in hidden_manual]
        if active_manual:
            with st.expander(f"手動入力の一覧・削除（{len(active_manual)}件）"):
                st.caption("セルをクリックすると修正できます。消す行は「削除」にチェックを入れます。最後に「変更を保存」を押してください。ここで削除したものは元に戻せません。")
                ordered = sorted(active_manual, key=lambda entry: entry["date"], reverse=True)
                edited_manual = st.data_editor(
                    pd.DataFrame({
                        "削除": False,
                        "支払日": [pd.Timestamp(entry["date"]) for entry in ordered],
                        "内容": [entry["store"] for entry in ordered],
                        "通貨": [entry["currency"] for entry in ordered],
                        "金額": [entry["amount"] for entry in ordered],
                        "カテゴリ": [entry["category"] for entry in ordered],
                    }),
                    use_container_width=True,
                    hide_index=True,
                    num_rows="fixed",
                    column_config={
                        "支払日": st.column_config.DateColumn("支払日", format="YYYY/MM/DD"),
                        "金額": st.column_config.NumberColumn("金額", format="%.2f"),
                        "カテゴリ": st.column_config.SelectboxColumn(
                            "カテゴリ", options=CATEGORY_NAMES, required=True
                        ),
                    },
                    key=rows_key("manual_list_", [json.dumps(entry) for entry in ordered]),
                )
                if st.button("変更を保存"):
                    try:
                        remaining = [
                            make_manual_entry(
                                entry["id"], row["支払日"], row["内容"],
                                row["通貨"], row["金額"], row["カテゴリ"],
                            )
                            for entry, row in zip(ordered, edited_manual.to_dict("records"))
                            if not row["削除"]
                        ]
                    except ValueError as exc:
                        st.error(f"保存していません。{exc}")
                    else:
                        save_json(MANUAL_FILE, remaining + hidden_manual)
                        st.rerun()

    st.divider()
    detail_filter = st.radio(
        "絞り込み",
        ["全明細", "その他のみ", "集計しない明細のみ", "削除した明細のみ"],
        horizontal=True,
    )
    st.caption(
        "「集計しない」にチェックを入れると、合計・グラフ・ランキング・旅行から除かれます。"
        "チェックを外せば元に戻ります。"
        "カテゴリの変更も含めて、変更は自動で保存されます。"
        "一覧からも消したい明細は「選択」にチェックを入れて、表の下の削除ボタンを押してください。"
    )
    show_deleted = detail_filter == "削除した明細のみ"
    editor_source = (full_df[is_deleted] if show_deleted else visible_df).copy()
    if show_deleted:
        st.caption("対象月や集計する期間に関係なく、削除した明細を表示しています。")
    elif selected_month != "全期間":
        editor_source = editor_source[editor_source["年月"].eq(selected_month)]
    if not all_currencies:
        editor_source = editor_source[editor_source["通貨"].eq(selected_currency)]
    editor_source["集計しない"] = is_unselected.loc[editor_source.index]
    editor_source["選択"] = False
    if detail_filter == "集計しない明細のみ":
        editor_source = editor_source[editor_source["集計しない"]]
    if detail_filter == "その他のみ":
        editor_source = editor_source[
            editor_source["カテゴリ"].eq("その他")
        ]

    if selected_currency == "全通貨（日本円換算合算）":
        editor_df = editor_source[
            ["選択", "集計しない", "取引日", "店舗名", "日本円換算額", "区分", "カテゴリ", "資料種別"]
        ].copy()
        editor_df = editor_df.rename(columns={"日本円換算額": "金額（JPY）"})
    else:
        editor_df = editor_source[
            ["選択", "集計しない", "取引日", "店舗名", "金額", "日本円換算額", "区分", "カテゴリ", "資料種別"]
        ].copy()
        editor_df = editor_df.rename(columns={"金額": f"金額（{selected_currency}）"})
    editor_df["取引日"] = pd.to_datetime(
        editor_df["取引日"], errors="coerce"
    ).dt.strftime("%Y/%m/%d")
    amount_column_name = (
        "金額（JPY）"
        if selected_currency == "全通貨（日本円換算合算）"
        else f"金額（{selected_currency}）"
    )

    edited = st.data_editor(
        editor_df,
        use_container_width=True,
        hide_index=True,
        num_rows="fixed",
        column_config={
            "選択": st.column_config.CheckboxColumn("選択", disabled=deleted_error),
            "集計しない": st.column_config.CheckboxColumn("集計しない", disabled=excluded_error),
            "資料種別": st.column_config.TextColumn("資料", disabled=True),
            "取引日": st.column_config.TextColumn("日付", disabled=True),
            "店舗名": st.column_config.TextColumn("店舗名", disabled=True),
            amount_column_name: st.column_config.NumberColumn(
                amount_column_name,
                format="¥%.0f" if selected_currency == "全通貨（日本円換算合算）" else "%.2f",
                disabled=True,
            ),
            "日本円換算額": st.column_config.NumberColumn(
                "日本円",
                format="¥%.0f",
                disabled=True,
            ),
            "区分": st.column_config.TextColumn("区分", disabled=True),
            "カテゴリ": st.column_config.SelectboxColumn(
                "カテゴリ",
                options=CATEGORY_NAMES,
                required=True,
            ),
        },
        key=rows_key("transactions_editor_", transaction_ids(editor_source)),
    )

    if len(edited) == len(editor_source):
        excluded_now = edited["集計しない"].fillna(False).astype(bool).tolist()
        exclusion_changed = (
            not excluded_error and excluded_now != editor_source["集計しない"].tolist()
        )
        if exclusion_changed:
            for index, flag in zip(editor_source.index, excluded_now):
                if flag:
                    excluded_ids.add(transaction_id[index])
                else:
                    excluded_ids.discard(transaction_id[index])
            save_json(EXCLUDED_FILE, sorted(excluded_ids))
        changed_categories = edited["カテゴリ"].tolist()
        original_categories = editor_source["カテゴリ"].tolist()
        if changed_categories != original_categories:
            editor_source["カテゴリ"] = changed_categories
            full_df.loc[editor_source.index, "カテゴリ"] = changed_categories
            new_categories = {
                approval: category
                for approval, category in zip(editor_source["承認番号"], changed_categories)
                if str(approval).startswith(MANUAL_PREFIX)
            }
            if new_categories:  # 手動入力のカテゴリはファイルにも保存する
                save_json(MANUAL_FILE, [
                    {**entry, "category": new_categories.get(MANUAL_PREFIX + entry["id"], entry["category"])}
                    for entry in manual_entries
                ])
            if not category_edits_error:
                for index, new, old in zip(
                    editor_source.index, changed_categories, original_categories
                ):
                    if new == old or str(editor_source.at[index, "承認番号"]).startswith(MANUAL_PREFIX):
                        continue
                    if new == classify_store(editor_source.at[index, "店舗名"], rules):
                        category_edits.pop(transaction_id[index], None)
                    else:
                        category_edits[transaction_id[index]] = new
                save_json(CATEGORY_EDITS_FILE, category_edits)
            st.session_state.pdf_transactions = full_df
        if exclusion_changed or changed_categories != original_categories:
            st.rerun()

    chosen_ids = {
        transaction_id[index]
        for index, flag in zip(editor_source.index, edited["選択"])
        if flag is True or flag == 1
    }
    if show_deleted:
        action_label = f"選択した {len(chosen_ids)} 件を元に戻す"
    else:
        action_label = f"選択した {len(chosen_ids)} 件を削除"
    if st.button(
        action_label,
        key="delete_or_restore",
        disabled=deleted_error or not chosen_ids,
        help="PDFやCSVのファイルは変わりません。「削除した明細のみ」からいつでも元に戻せます。",
    ):
        if show_deleted:
            deleted_ids -= chosen_ids
        else:
            deleted_ids |= chosen_ids
        save_json(DELETED_FILE, sorted(deleted_ids))
        st.rerun()

    st.download_button(
        "明細CSVをダウンロード",
        data=edited.drop(columns="選択").to_csv(index=False).encode("utf-8-sig"),
        file_name="sonybank_pdf_transactions.csv",
        mime="text/csv",
    )

    st.divider()
    st.subheader("「その他」の店舗別まとめ")
    other_source = month_filtered[
        month_filtered["カテゴリ"].eq("その他")
    ]
    if other_source.empty:
        st.info("「その他」に分類された明細はありません。")
    else:
        sort_mode = st.radio(
            "並べ替え",
            ["合計金額が高い順", "利用回数が多い順"],
            horizontal=True,
        )
        if selected_currency == "全通貨（日本円換算合算）":
            other_summary = (
                other_source.groupby("店舗名", as_index=False)
                .agg(
                    利用回数=("店舗名", "size"),
                    元の取引件数=("店舗名", "size"),
                    円合計=("日本円換算額", "sum"),
                )
            )
            other_summary["外貨合計"] = other_summary["円合計"]
        else:
            other_summary = (
                other_source.groupby("店舗名", as_index=False)
                .agg(
                    利用回数=("店舗名", "size"),
                    元の取引件数=("店舗名", "size"),
                    外貨合計=("支出額", "sum"),
                )
            )
            other_summary["円合計"] = (
                other_summary["外貨合計"]
                * rates.get(selected_currency, 1.0)
            )
        sort_column = "外貨合計" if sort_mode == "合計金額が高い順" else "利用回数"
        other_summary = other_summary.sort_values(
            [sort_column, "店舗名"],
            ascending=[False, True],
        )
        st.dataframe(other_summary, use_container_width=True, hide_index=True)

        st.text_area(
            "その他の店舗名リスト",
            value="\n".join(sorted(other_source["店舗名"].unique())),
            height=180,
        )

        keyword_store = st.selectbox(
            "店舗名からキーワードを選択",
            [""] + sorted(other_source["店舗名"].unique()),
        )
        keyword = st.text_input("キーワード", value=keyword_store)
        target_category = st.selectbox(
            "割り当てるカテゴリ",
            CATEGORY_NAMES[:-1],
        )
        if st.button("辞書に追加"):
            if keyword.strip():
                rules[target_category] = list(
                    dict.fromkeys(rules.get(target_category, []) + [keyword.strip()])
                )
                save_rules(rules)
                st.session_state.pdf_transactions["カテゴリ"] = reclassify(
                    st.session_state.pdf_transactions, rules, category_edits
                )
                st.success("categories.jsonを更新し、再分類しました")
                st.rerun()
            else:
                st.warning("キーワードを入力してください")

with csv_tab:
    st.subheader("普通預金取引履歴（補完用）")
    st.caption(
        "Visaデビットのほか、振込・送金・引き落としなども確認できます。"
        "ホームなどの合計に入るのは「合計に追加」の行だけです。"
        "PDFと同じ取引、PDFのある月（同じ通貨）の行は二重計上を防ぐため除きます。"
        "集計する期間を指定した場合は、さらにその期間内の行だけが合計に入ります。"
        "「集計しない」にした明細と、削除した明細も合計から除かれます。"
    )
    if internal_count:
        st.caption(f"口座内の移動（振替・両替・定期預金・利息など）{internal_count:,}件は除いています。")
    if ledger.empty:
        st.info("サイドバーから普通預金取引履歴をアップロードしてください。")
    else:
        kind_filter = st.radio(
            "種別フィルター",
            ["すべて", "Visaデビットのみ", "振込・その他のみ"],
            horizontal=True,
        )
        ledger_view = ledger
        if kind_filter == "Visaデビットのみ":
            ledger_view = ledger[ledger["種類"].eq(DEBIT_KIND)]
        elif kind_filter == "振込・その他のみ":
            ledger_view = ledger[ledger["種類"].ne(DEBIT_KIND)]

        status_filter = st.selectbox(
            "合計での扱い", ["すべて"] + sorted(ledger["扱い"].unique())
        )
        if status_filter != "すべて":
            ledger_view = ledger_view[ledger_view["扱い"].eq(status_filter)]

        if ledger_view.empty:
            st.info("この条件に当てはまる取引はありません。")
        else:
            # 払出はプラス（支出）、預入はマイナス（返金・入金）で表示する
            display_csv = ledger_view[
                ["取引日", "種類", "店舗名", "通貨", "引出額", "預入額", "金額", "扱い", "摘要", "ファイル"]
            ].rename(columns={"店舗名": "店舗名・相手先", "引出額": "払出額", "金額": "純支出額"})
            display_csv["預入額"] = 0.0 - display_csv["預入額"]
            amount_columns = {
                name: st.column_config.NumberColumn(name, format="%.2f")
                for name in ("払出額", "預入額", "純支出額")
            }
            st.markdown("**通貨ごとの合計**（純支出額 = 払出額 − 預入額）")
            st.dataframe(
                display_csv.groupby(["種類", "通貨"], as_index=False).agg(
                    件数=("純支出額", "size"),
                    払出額=("払出額", "sum"),
                    預入額=("預入額", "sum"),
                    純支出額=("純支出額", "sum"),
                ),
                use_container_width=True,
                hide_index=True,
                column_config=amount_columns,
            )
            st.markdown("**明細**")
            display_csv["取引日"] = display_csv["取引日"].dt.strftime("%Y/%m/%d")
            st.dataframe(
                display_csv,
                use_container_width=True,
                hide_index=True,
                column_config=amount_columns,
            )
            st.download_button(
                "表示中の明細をダウンロード",
                data=display_csv.to_csv(index=False).encode("utf-8-sig"),
                file_name="sonybank_past_csv_transactions.csv",
                mime="text/csv",
            )

# 表示設定は変わったときだけ保存する。失敗しても集計には影響しない
view_text = json.dumps(view, sort_keys=True)
if view_text != st.session_state.saved_view:
    try:
        save_json(VIEW_FILE, view)
        st.session_state.saved_view = view_text
    except OSError as exc:
        st.sidebar.warning(f"表示設定を保存できませんでした: {exc}")
