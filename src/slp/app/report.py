"""후보지 리포트 다운로드 (PDF / Excel / CSV)."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_FONT = None


def _font() -> str:
    global _FONT
    if _FONT:
        return _FONT
    for p in (Path("C:/Windows/Fonts/malgun.ttf"), Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
              Path("/System/Library/Fonts/AppleSDGothicNeo.ttc")):
        if p.exists() and p.suffix == ".ttf":
            pdfmetrics.registerFont(TTFont("KR", str(p)))
            _FONT = "KR"
            return _FONT
    pdfmetrics.registerFont(UnicodeCIDFont("HYSMyeongJo-Medium"))
    _FONT = "HYSMyeongJo-Medium"
    return _FONT


def eok(v) -> str:
    return "-" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v / 1e8:,.1f}억"


def fmt_num(v, digits=0) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "-"
    return f"{v:,.{digits}f}"


def summary_display(summary: pd.DataFrame) -> pd.DataFrame:
    """상권 요약 표를 사람이 읽는 문자열로."""
    pct_rows = {"1인가구 비율", "30~50대 비율", "최근 3년 세대 증감", "아파트 세대 비중"}
    money_rows = {"식료품 카드소비(월, 거주지 기준)"}
    won_rows = {"세대당 소비(월)"}
    out = summary.copy().astype(object)
    for idx in summary.index:
        for col in summary.columns:
            v = summary.at[idx, col]
            if idx in pct_rows:
                out.at[idx, col] = "-" if pd.isna(v) else f"{v * 100:.1f}%"
            elif idx in money_rows:
                out.at[idx, col] = eok(v)
            elif idx in won_rows:
                out.at[idx, col] = "-" if pd.isna(v) else f"{v / 1e4:,.1f}만원"
            else:
                out.at[idx, col] = fmt_num(v)
    return out


def key_metrics(r: dict) -> list[tuple[str, str]]:
    s, t, b = r["sales_m"], r["txn_d"], r["basket"]
    d = r.get("sales_d") or {k: v / 28 for k, v in s.items()}
    rows = [
        ("예상 매출(월, 중간값)", f"{eok(s['p50'])}  [보수적 {eok(s['p10'])} ~ 낙관적 {eok(s['p90'])}]"),
        ("예상 일매출 (영업일 28일)", f"{fmt_num(d['p50'] / 1e4)}만원  [{fmt_num(d['p10'] / 1e4)} ~ {fmt_num(d['p90'] / 1e4)}만원]"),
        ("예상 매출(연)", f"{eok(r['sales_y']['p50'])}"),
        ("예상 객수(일)", f"{fmt_num(t['p50'])}명  [{fmt_num(t['p10'])} ~ {fmt_num(t['p90'])}]"),
        ("객단가", f"{fmt_num(b['p50'])}원  [{fmt_num(b['p10'])} ~ {fmt_num(b['p90'])}]"),
        ("유사 점포 비교 / 거리·면적 흡인력 모델", f"{eok(r['analog']['p50'])} / {eok(r['huff']['new_sales'])}"),
        ("추세", f"{r['trend']['badge']['badge']} {' · '.join(r['trend']['badge'].get('flags', []))}"),
    ]
    if r.get("cannibal_m"):
        rows.append(("잠식 후 순증(월)", f"{eok(r['net_m'])} (잠식 {r['huff']['cannibal_rate'] * 100:.1f}%)"))
    return rows


def pdf_report(r: dict, site: dict) -> bytes:
    f = _font()
    st = ParagraphStyle("n", fontName=f, fontSize=9, leading=12)
    h1 = ParagraphStyle("h1", fontName=f, fontSize=15, leading=20, spaceAfter=6)
    h2 = ParagraphStyle("h2", fontName=f, fontSize=11, leading=15, spaceBefore=8, spaceAfter=4)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm)

    def table(data, widths=None):
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), f), ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF1F5")),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#C8CDD5")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        return t

    summ = r["summary"]
    el = [Paragraph("후보지 출점 분석 리포트", h1),
          Paragraph(f"{summ['address']} · 용도지역 {summ['zoning']} · ({site['lat']:.5f}, {site['lon']:.5f})", st),
          Paragraph(f"포맷 {site['category']} · 매장면적 {site['area_m2']:,.0f}㎡ · 자사 브랜드 {site.get('brand') or '-'}"
                    f" · 상권 {site['area_desc']}", st), Spacer(1, 6),
          Paragraph("핵심 지표", h2), table([["항목", "값"]] + [list(x) for x in key_metrics(r)], [45 * mm, 135 * mm])]
    sd = summary_display(summ["summary"])
    el += [Paragraph("상권 요약 (1차 / 2차 / 3차)", h2),
           table([["항목"] + list(sd.columns)] + [[i] + list(sd.loc[i]) for i in sd.index],
                 [60 * mm, 40 * mm, 40 * mm, 40 * mm])]
    apt = summ["apt"].head(10)
    if len(apt):
        el += [Paragraph("아파트 단지 TOP 10 (세대수)", h2),
               table([["단지명", "세대수", "입주년도", "상태", "차수", "거리(km)"]] +
                     [[a["name"], f"{a['households']:,}", a["입주년도"], a["상태"], f"{a['차수']}차",
                       f"{a['거리(km)']:.2f}"] for _, a in apt.iterrows()])]
    comp = summ["competitors"]
    comp = comp[comp["category"].isin(["대형마트", "SSM", "식자재마트"])].head(10)
    if len(comp):
        el += [Paragraph("주요 경쟁점 (대형 포맷, 가까운 순)", h2),
               table([["점포", "포맷", "면적(㎡)", "차수", "거리(km)"]] +
                     [[c["name"], c["category"], f"{c['floor_area_m2']:,.0f}", f"{c['차수']}차",
                       f"{c['거리(km)']:.2f}"] for _, c in comp.iterrows()])]
    m = r["meta"]
    el += [Spacer(1, 8), Paragraph(
        f"공공데이터·카드매출 기반 추정치. 데이터 기준 기간 {m['data_period'][0]}~{m['data_period'][1]}, "
        f"모델 타깃 기간 {m['label_period'][0]}~{m['label_period'][1]}, 학습 범위: {m['training_scope']}. "
        f"객수는 카드 결제건수 기반 대용치로 실제 영수증 객수와 다를 수 있음."
        + (" ※ 합성(가짜) 데이터로 만든 프로토타입 결과임." if m["data_mode"] == "synthetic" else ""), st)]
    doc.build(el)
    return buf.getvalue()


def excel_report(r: dict, site: dict) -> bytes:
    buf = io.BytesIO()
    summ = r["summary"]
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame(key_metrics(r), columns=["항목", "값"]).to_excel(xw, sheet_name="핵심지표", index=False)
        summ["summary"].to_excel(xw, sheet_name="상권요약")
        summ["apt"][["name", "households", "입주년도", "상태", "차수", "거리(km)", "lat", "lon"]].to_excel(
            xw, sheet_name="아파트단지", index=False)
        summ["competitors"][["name", "brand", "category", "floor_area_m2", "차수", "거리(km)", "lat", "lon"]].to_excel(
            xw, sheet_name="경쟁점", index=False)
        r["analog"]["table"][["store_id", "category", "brand", "floor_area_m2", "similarity", "label", "adj_sales"]] \
            .to_excel(xw, sheet_name="유사점포", index=False)
        r["trend"]["table"].to_excel(xw, sheet_name="추세", index=False)
        pd.DataFrame([site]).to_excel(xw, sheet_name="설정", index=False)
    return buf.getvalue()
