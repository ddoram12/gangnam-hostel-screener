import datetime
import html
import numbers
import re
from io import BytesIO
import pandas as pd


def compute_per_hotel_summary(snap_df: pd.DataFrame) -> pd.DataFrame:
    """가격 캘린더 스냅샷에서 숙소별·기준인원별 평일·주말 ADR과 전량마감률·만실임박 요약 표를 생성합니다."""
    if snap_df is None or snap_df.empty:
        return pd.DataFrame()
    group_cols = ["경쟁숙소", "기준인원"] if "기준인원" in snap_df.columns else ["경쟁숙소"]
    rows = []
    for keys, grp in snap_df.groupby(group_cols, sort=False):
        h_name = keys[0] if isinstance(keys, tuple) else keys
        adults_val = keys[1] if isinstance(keys, tuple) and len(keys) > 1 else None
        h_wd = grp[grp["요일구분"] == "평일(일~목)"]
        h_we = grp[grp["요일구분"] == "주말(금·토)"]
        h_wd_valid = h_wd["노출판매가(원)"].dropna()
        h_we_valid = h_we["노출판매가(원)"].dropna()
        h_wd_adr = float(h_wd_valid.mean()) if not h_wd_valid.empty else 0.0
        h_we_adr = float(h_we_valid.mean()) if not h_we_valid.empty else (h_wd_adr * 1.35 if h_wd_adr > 0 else 0.0)
        h_wd_occ = float((h_wd["예약상태"] == "마감/미노출").mean() * 100.0) if not h_wd.empty else 0.0
        h_we_occ = float((h_we["예약상태"] == "마감/미노출").mean() * 100.0) if not h_we.empty else 0.0
        surge_cnt = int((grp["노출판매가(원)"].dropna() >= (h_wd_adr * 1.8)).sum()) if h_wd_adr > 0 else 0
        open_cnt = int(grp["노출판매가(원)"].notna().sum())
        row_dict = {"경쟁숙소": h_name}
        if adults_val is not None:
            row_dict["기준인원"] = f"{int(adults_val)}인 기준"
        row_dict.update({
            "평일 ADR(원)": round(h_wd_adr) if h_wd_adr > 0 else None,
            "주말 ADR(원)": round(h_we_adr) if h_we_adr > 0 else None,
            "평일 전량마감률(%)": round(h_wd_occ, 1),
            "주말 전량마감률(%)": round(h_we_occ, 1),
            "만실임박(가격급등)": f"{surge_cnt}일" if surge_cnt > 0 else "-",
            "판매노출일수": f"{open_cnt} / {len(grp)}일",
        })
        rows.append(row_dict)
    return pd.DataFrame(rows)


def _norm_addr(raw: str) -> str:
    s = str(raw or "").split(",")[0].split("(")[0].strip()
    for full, short in [
        ("서울특별시", "서울"), ("부산광역시", "부산"), ("대구광역시", "대구"),
        ("인천광역시", "인천"), ("광주광역시", "광주"), ("대전광역시", "대전"),
        ("울산광역시", "울산"), ("세종특별자치시", "세종"), ("제주특별자치도", "제주"),
        ("강원특별자치도", "강원"), ("전북특별자치도", "전북"),
    ]:
        s = s.replace(full, short)
    return s.replace(" ", "").lower()


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _prepare_clean_tables(analysis_result: dict | None) -> dict:
    """1~3번 탭의 원시 데이터를 화면과 동일한 깔끔한 한글 표들로 변환합니다."""
    if not analysis_result:
        return {}

    geo = analysis_result.get("geo", {})
    bld = analysis_result.get("bld_data", {})
    titles = bld.get("title", [])
    main_t = titles[0] if titles else {}
    tot_area = float(main_t.get("totArea") or 0)
    septic_list = bld.get("septic", [])
    septic_capa = sum(int(float(s.get("capaPsper") or 0)) for s in septic_list)
    zoning_names = sorted({str(z.get("jijiguCdNm")) for z in bld.get("zoning", []) if z.get("jijiguCdNm")})
    schools = analysis_result.get("schools_200m", [])

    building_summary_df = pd.DataFrame([{
        "지번주소": geo.get("address_name", ""),
        "도로명주소": geo.get("road_address", ""),
        "건물명": main_t.get("bldNm") or "건물명 미등재",
        "현재주용도": main_t.get("mainPurpsCdNm") or "정보없음",
        "연면적(㎡)": round(tot_area, 1),
        "연면적(평)": round(tot_area * 0.3025, 1),
        "층수": f"지하{main_t.get('ugrndFlrCnt') or '-'}/지상{main_t.get('grndFlrCnt') or '-'}층",
        "승강기(대)": int(main_t.get("rideUseElvtCnt") or 0),
        "정화조용량(인)": septic_capa if septic_capa > 0 else "하수직결/미등재",
        "위반건축물": "위반건축물 등재(위험)" if str(main_t.get("vltnBldYn") or "0") == "1" else "미등재(정상)",
        "반경200m학교수": len(schools),
        "등재용도지역": ", ".join(zoning_names) if zoning_names else "미등재",
    }])

    floors = bld.get("floors", [])
    floors_df = pd.DataFrame([{
        "층구분": f.get("flrGbCdNm", ""),
        "층수": f.get("flrNoNm", ""),
        "주용도": f.get("mainPurpsCdNm", ""),
        "기타용도": f.get("etcPurps", ""),
        "면적(㎡)": float(f.get("area") or 0),
        "면적(평)": round(float(f.get("area") or 0) * 0.3025, 2),
    } for f in floors]) if floors else pd.DataFrame()

    septic_df = pd.DataFrame([{
        "형식": s.get("modeCdNm", ""),
        "처리대상인원": s.get("capaPsper", ""),
        "용량(㎥)": s.get("capaLube", ""),
    } for s in septic_list]) if septic_list else pd.DataFrame()

    subway_raw = analysis_result.get("subway_df", pd.DataFrame())
    subway_df = subway_raw[["역명", "거리(m)", "예상도보(분)"]].copy() if not subway_raw.empty else pd.DataFrame()

    tour_raw = analysis_result.get("tour_df", pd.DataFrame())
    if not tour_raw.empty:
        poi_non = tour_raw[tour_raw["contentTypeId"] != "32"]
        poi_cols = [c for c in ["명칭", "카테고리", "거리(m)", "주소", "전화번호"] if c in poi_non.columns]
        poi_df = poi_non[poi_cols].copy()
    else:
        poi_df = pd.DataFrame()

    mois_t = analysis_result.get("mois_df", pd.DataFrame())
    mois_g = analysis_result.get("mois_gen_df", pd.DataFrame())
    mois_all = pd.concat([d for d in (mois_t, mois_g) if not d.empty], ignore_index=True) if (not mois_t.empty or not mois_g.empty) else pd.DataFrame()
    if not mois_all.empty:
        mois_all["_dk"] = mois_all["사업장명"].astype(str).str.replace(" ", "", regex=False).str.lower()
        mois_all["_ha"] = mois_all["시설면적(㎡)"].notna() if "시설면적(㎡)" in mois_all.columns else False
        mois_all = (
            mois_all.sort_values(["거리(m)", "_ha"], ascending=[True, False])
            .drop_duplicates(subset=["_dk"], keep="first")
            .drop(columns=["_dk", "_ha"], errors="ignore")
            .reset_index(drop=True)
        )

    kakao_raw = analysis_result.get("kakao_lodging_df", pd.DataFrame())
    kakao_df = pd.DataFrame()
    if not kakao_raw.empty:
        k_disp = kakao_raw.copy().reset_index(drop=True)
        mois_meta_map, mois_addr_map, mois_recs = {}, {}, []
        if not mois_all.empty:
            for _, mr in mois_all.iterrows():
                meta = {
                    "영업시작일": mr.get("영업시작일", ""),
                    "객실수(실)": mr.get("객실수(실)"),
                    "lat": mr.get("lat"),
                    "lng": mr.get("lng"),
                }
                mois_recs.append(meta)
                nm_k = str(mr["사업장명"]).replace(" ", "").lower()
                if nm_k:
                    mois_meta_map[nm_k] = meta
                ad_k = _norm_addr(mr.get("도로명주소", ""))
                if ad_k:
                    mois_addr_map[ad_k] = meta

        m_dates, m_rooms = [], []
        for _, kr in k_disp.iterrows():
            kn = str(kr["업소명"]).replace(" ", "").lower()
            ka = _norm_addr(kr["주소"])
            found = mois_meta_map.get(kn) or next((v for mk, v in mois_meta_map.items() if mk and (mk in kn or kn in mk)), None)
            if not found and ka:
                found = mois_addr_map.get(ka) or next((v for ma, v in mois_addr_map.items() if ka in ma or ma in ka), None)
            if not found and mois_recs and kr.get("lat") and kr.get("lng"):
                klat, klng = float(kr["lat"]), float(kr["lng"])
                closest = min(
                    (m for m in mois_recs if m.get("lat") and m.get("lng")),
                    key=lambda m: _haversine_m(klat, klng, float(m["lat"]), float(m["lng"])),
                    default=None,
                )
                if closest and _haversine_m(klat, klng, float(closest["lat"]), float(closest["lng"])) <= 35:
                    found = closest
            m_dates.append((found["영업시작일"] or "-") if found else "-")
            rc = found.get("객실수(실)") if found else None
            m_rooms.append(f"{int(rc)}실" if pd.notna(rc) and rc else "-")
        k_disp["영업시작일(인허가)"] = m_dates
        k_disp["객실수"] = m_rooms
        k_cols = [c for c in ["업소명", "세부분류", "거리(m)", "영업시작일(인허가)", "객실수", "준공년월", "건물규모", "주소"] if c in k_disp.columns]
        kakao_df = k_disp[k_cols].copy()

    mois_cols = [c for c in ["사업장명", "업태구분", "영업시작일", "객실수(실)", "시설면적(㎡)", "총층수", "거리(m)", "도로명주소"] if c in mois_all.columns] if not mois_all.empty else []
    mois_clean_df = mois_all[mois_cols].copy() if mois_cols else pd.DataFrame()

    return {
        "building_summary_df": building_summary_df,
        "floors_df": floors_df,
        "septic_df": septic_df,
        "subway_df": subway_df,
        "poi_df": poi_df,
        "kakao_df": kakao_df,
        "mois_df": mois_clean_df,
        "schools": schools,
    }


def _auto_fit_excel_columns(writer: pd.ExcelWriter):
    """엑셀 시트별 열 너비를 내용 길이에 맞게 자동 조정합니다."""
    for ws in writer.sheets.values():
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                val = str(cell.value or "")
                # 한글은 폭이 넓으므로 가중치 적용
                disp_len = sum(2 if ord(ch) > 127 else 1 for ch in val)
                if disp_len > max_len:
                    max_len = disp_len
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, 10), 48)


def _clean_hotel_key(name: str) -> str:
    """숙소명에서 괄호 기호·특수문자·공백을 제거하되 괄호 안 핵심 상호는 유지합니다."""
    return re.sub(r"[^0-9a-zA-Z가-힣]", "", str(name or "")).lower()


def _name_variants(name: str) -> list[str]:
    """원본, 괄호 제거 버전, 괄호 내부 텍스트까지 비교 후보 목록으로 생성합니다."""
    raw = str(name or "")
    variants = [_clean_hotel_key(raw)]
    no_paren = _clean_hotel_key(re.sub(r"\([^)]*\)", "", raw))
    if no_paren:
        variants.append(no_paren)
    for inner in re.findall(r"\(([^)]*)\)", raw):
        ik = _clean_hotel_key(inner)
        if ik:
            variants.append(ik)
    return list(dict.fromkeys([v for v in variants if len(v) >= 2]))


def _find_meta_fuzzy(query: str, meta_map: dict[str, dict]) -> dict | None:
    """정확 일치, 괄호 안 상호 포함, 핵심 2글자 바이그램 유사도로 메타데이터를 찾습니다."""
    q_variants = _name_variants(query)
    if not q_variants:
        return None
    for qk in q_variants:
        if qk in meta_map:
            return meta_map[qk]
    for qk in q_variants:
        for mk, mv in meta_map.items():
            if mk and (mk in qk or qk in mk):
                return mv
    strip_re = r"(호텔|호스텔|모텔|여관|게스트하우스|스테이|레지던스|관광|주식회사|주|서울|부산|강남|성수|건대|해운대|명동|홍대|점|hotel|hostel|stay|seoul|busan|and|앤|스파|프리미어|베니키아)"
    for qk in q_variants:
        hk_core = re.sub(strip_re, "", qk)
        if len(hk_core) < 2:
            continue
        h_grams = {hk_core[i : i + 2] for i in range(len(hk_core) - 1)}
        best_mv, best_score = None, 0.0
        for mk, mv in meta_map.items():
            mk_core = re.sub(strip_re, "", mk)
            if len(mk_core) < 2:
                continue
            if hk_core in mk_core or mk_core in hk_core:
                return mv
            m_grams = {mk_core[i : i + 2] for i in range(len(mk_core) - 1)}
            score = len(h_grams & m_grams) / max(1, min(len(h_grams), len(m_grams)))
            if score >= 0.6 and score > best_score:
                best_score = score
                best_mv = mv
        if best_mv:
            return best_mv
    return None


def _attach_comp_meta_to_summary(
    per_hotel_df: pd.DataFrame, comp_df: pd.DataFrame | None, tables: dict
) -> pd.DataFrame:
    """Comp Set 숙소별 요약 표에 영업시작일과 객실수 컬럼을 추가합니다."""
    if per_hotel_df is None or per_hotel_df.empty:
        return per_hotel_df

    meta_map: dict[str, dict] = {}
    # 1. 행안부 인허가 테이블에서 수집 (원본명 + 괄호 안 상호명 모두 등록)
    mois_df = tables.get("mois_df", pd.DataFrame()) if tables else pd.DataFrame()
    if not mois_df.empty:
        for _, r in mois_df.iterrows():
            rc = r.get("객실수(실)")
            meta_entry = {
                "영업시작일": str(r.get("영업시작일") or "").strip() or "-",
                "객실수": f"{int(rc)}실" if pd.notna(rc) and rc else "-",
            }
            for vk in _name_variants(str(r.get("사업장명", ""))):
                meta_map[vk] = meta_entry

    # 2. Comp Set 비고란(개업:YYYY-MM-DD / NN실) 및 입력숙소명<->구글매칭명 연결 보충
    alias_map: dict[str, str] = {}
    if comp_df is not None and not comp_df.empty:
        for _, r in comp_df.iterrows():
            in_nm = str(r.get("입력숙소명") or "")
            g_nm = str(r.get("구글매칭명") or "")
            if in_nm and g_nm:
                alias_map[_clean_hotel_key(g_nm)] = in_nm
            note = str(r.get("비고") or "")
            m_open = re.search(r"개업[:\s]*([0-9]{4}-[0-9]{2}-[0-9]{2})", note)
            m_room = re.search(r"(\d+)\s*실", note)
            open_s = m_open.group(1) if m_open else ""
            room_s = f"{m_room.group(1)}실" if m_room else ""
            if open_s or room_s:
                for col_name in ("구글매칭명", "입력숙소명"):
                    for nm in _name_variants(str(r.get(col_name) or "")):
                        cur = meta_map.get(nm, {"영업시작일": "-", "객실수": "-"})
                        if cur["영업시작일"] == "-" and open_s:
                            cur["영업시작일"] = open_s
                        if cur["객실수"] == "-" and room_s:
                            cur["객실수"] = room_s
                        meta_map[nm] = cur

    open_dates, room_counts = [], []
    for _, r in per_hotel_df.iterrows():
        h_name = str(r.get("경쟁숙소", ""))
        found = _find_meta_fuzzy(h_name, meta_map)
        if (not found or found["영업시작일"] == "-" or found["객실수"] == "-") and _clean_hotel_key(h_name) in alias_map:
            found2 = _find_meta_fuzzy(alias_map[_clean_hotel_key(h_name)], meta_map)
            if found2:
                if not found:
                    found = found2
                else:
                    if found["영업시작일"] == "-" and found2["영업시작일"] != "-":
                        found["영업시작일"] = found2["영업시작일"]
                    if found["객실수"] == "-" and found2["객실수"] != "-":
                        found["객실수"] = found2["객실수"]
        open_dates.append(found["영업시작일"] if found else "-")
        room_counts.append(found["객실수"] if found else "-")

    out = per_hotel_df.copy()
    out.insert(1, "영업시작일", open_dates)
    out.insert(2, "객실수", room_counts)
    return out


def build_full_excel_bytes(
    analysis_result: dict | None,
    comp_df: pd.DataFrame,
    comp_snap_df: pd.DataFrame | None,
    sim_summary: dict | None,
    breakdown_df: pd.DataFrame | None,
) -> bytes:
    """1~5번 탭 전체 검토 내용을 정제된 한글 표로 통합 엑셀(.xlsx) 바이트에 저장합니다."""
    tables = _prepare_clean_tables(analysis_result)
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        meta_row = {
            "보고서작성일": datetime.date.today().strftime("%Y-%m-%d"),
            "후보건물주소": (analysis_result or {}).get("geo", {}).get("address_name", "미조회 (스크리닝 실행 전)"),
            "등록된CompSet수": len(comp_df) if comp_df is not None else 0,
            "수지시뮬레이션포함": "예" if sim_summary else "아니오 (5번 탭 확인 후 재저장)",
        }
        pd.DataFrame([meta_row]).to_excel(writer, sheet_name="00_검토개요", index=False)

        if tables:
            if not tables["building_summary_df"].empty:
                tables["building_summary_df"].to_excel(writer, sheet_name="01_건축물_인허가진단", index=False)
            if not tables["floors_df"].empty:
                tables["floors_df"].to_excel(writer, sheet_name="01_2_층별개요", index=False)
            if not tables["septic_df"].empty:
                tables["septic_df"].to_excel(writer, sheet_name="01_3_오수정화시설", index=False)
            if not tables["subway_df"].empty:
                tables["subway_df"].to_excel(writer, sheet_name="02_역세권분석", index=False)
            if not tables["poi_df"].empty:
                tables["poi_df"].to_excel(writer, sheet_name="02_2_관광공사POI", index=False)
            if not tables["kakao_df"].empty:
                tables["kakao_df"].to_excel(writer, sheet_name="03_반경내숙박_카카오", index=False)
            if not tables["mois_df"].empty:
                tables["mois_df"].to_excel(writer, sheet_name="03_2_행안부인허가숙박", index=False)

        if comp_df is not None and not comp_df.empty:
            comp_df[["입력숙소명", "구글매칭명", "비고", "등록일"]].to_excel(writer, sheet_name="04_CompSet_등록목록", index=False)
        if comp_snap_df is not None and not comp_snap_df.empty:
            per_hotel_df = _attach_comp_meta_to_summary(compute_per_hotel_summary(comp_snap_df), comp_df, tables)
            if not per_hotel_df.empty:
                per_hotel_df.to_excel(writer, sheet_name="04_2_CompSet_숙소별요약", index=False)
            comp_snap_df.to_excel(writer, sheet_name="04_3_CompSet_가격캘린더", index=False)

        if breakdown_df is not None and not breakdown_df.empty:
            breakdown_df.to_excel(writer, sheet_name="05_객실믹스_요일별매출", index=False)
        if sim_summary:
            pd.DataFrame([sim_summary]).to_excel(writer, sheet_name="06_임차수지총괄", index=False)

        _auto_fit_excel_columns(writer)

    return output.getvalue()


def _format_df_for_html(df: pd.DataFrame) -> pd.DataFrame:
    """HTML 표 출력 전 금액 및 숫자 컬럼에 천 단위 콤마(,)를 적용합니다."""
    out = df.copy()
    for col in out.columns:
        c_str = str(col)
        if c_str in ("체크인일자", "수집일자", "영업시작일", "등록일", "기준인원", "객실수", "만실임박(가격급등)", "판매노출일수"):
            continue
        is_pct_or_dec = any(k in c_str for k in ("(%)", "㎡", "(평)", "거리("))

        def _fmt_val(v):
            if pd.isna(v) or v is None or str(v).strip() in ("", "None", "nan"):
                return "-"
            if isinstance(v, numbers.Number) and not isinstance(v, bool):
                return f"{float(v):,.1f}" if is_pct_or_dec else f"{int(round(float(v))):,}"
            return v

        has_num = out[col].apply(lambda x: isinstance(x, numbers.Number) and not isinstance(x, bool) and pd.notna(x)).any()
        if pd.api.types.is_numeric_dtype(out[col]) or has_num:
            out[col] = out[col].apply(_fmt_val)
    return out


def _df_to_html(df: pd.DataFrame, max_rows: int | None = None) -> str:
    if df is None or df.empty:
        return "<p class='empty'>조회된 데이터가 없습니다.</p>"
    target = df.head(max_rows) if max_rows is not None else df
    formatted = _format_df_for_html(target)
    return formatted.to_html(index=False, classes="report-table", border=0, na_rep="-")


def build_printable_html_report(
    analysis_result: dict | None,
    comp_df: pd.DataFrame,
    comp_snap_df: pd.DataFrame | None,
    sim_summary: dict | None,
    breakdown_df: pd.DataFrame | None,
) -> str:
    """1~5번 탭 전체 검토 내용을 빠짐없이 A4 인쇄 및 PDF 저장용 HTML 보고서로 생성합니다."""
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    tables = _prepare_clean_tables(analysis_result)

    sec1_html = "<p class='empty'>입지 스크리닝을 실행한 후 출력하시면 건축물대장·상권 데이터가 포함됩니다.</p>"
    sec2_html = "<p class='empty'>입지 스크리닝 실행 후 역세권·상권·숙박 데이터가 표시됩니다.</p>"

    if tables:
        b_row = tables["building_summary_df"].iloc[0]
        schools = tables["schools"]
        school_names = ", ".join(f"{s['place_name']}({s['distance']}m)" for s in schools) if schools else "없음"
        sec1_html = f"""
        <div class="kpi-grid">
            <div class="kpi"><span>대상 건물</span><b>{html.escape(str(b_row['건물명']))}</b><small>{html.escape(str(b_row['지번주소']))}</small></div>
            <div class="kpi"><span>현재 주용도</span><b>{html.escape(str(b_row['현재주용도']))}</b><small>{html.escape(str(b_row['층수']))} · EV {b_row['승강기(대)']}대</small></div>
            <div class="kpi"><span>연면적 / 정화조</span><b>{b_row['연면적(㎡)']:,.1f} ㎡ ({b_row['연면적(평)']:,.1f}평)</b><small>정화조: {html.escape(str(b_row['정화조용량(인)']))}</small></div>
            <div class="kpi"><span>위반 / 학교(200m)</span><b>{html.escape(str(b_row['위반건축물']))}</b><small>학교 {b_row['반경200m학교수']}개소 ({html.escape(school_names)})</small></div>
        </div>
        <p class="note"><b>등재 용도지역·지구:</b> {html.escape(str(b_row['등재용도지역']))}</p>
        <h4>층별 개요 (전체)</h4>
        {_df_to_html(tables['floors_df'])}
        <h4>오수정화시설 상세</h4>
        {_df_to_html(tables['septic_df'])}
        """

        sub_df = tables["subway_df"]
        poi_df = tables["poi_df"]
        kakao_df = tables["kakao_df"]
        mois_df = tables["mois_df"]
        nearest_sub = f"{sub_df.iloc[0]['역명']} ({sub_df.iloc[0]['거리(m)']}m)" if not sub_df.empty else "없음"

        sec2_html = f"""
        <div class="kpi-grid">
            <div class="kpi"><span>최인접 지하철역</span><b>{html.escape(nearest_sub)}</b></div>
            <div class="kpi"><span>반경 내 지하철역</span><b>{len(sub_df)} 개역</b></div>
            <div class="kpi"><span>관광공사 집객 POI</span><b>{len(poi_df)} 건</b></div>
            <div class="kpi"><span>반경 내 숙박업소</span><b>카카오 {len(kakao_df)} / 인허가 {len(mois_df)}</b></div>
        </div>
        <h4>반경 내 지하철역 접근성 (전체 {len(sub_df)}개역)</h4>
        {_df_to_html(sub_df)}
        <h4>반경 내 숙박업소 — 카카오 로컬 전체 ({len(kakao_df)}건)</h4>
        {_df_to_html(kakao_df)}
        <h4>반경 내 숙박업소 — 행안부 인허가 전체 ({len(mois_df)}건)</h4>
        {_df_to_html(mois_df)}
        <h4>한국관광공사 집객 POI 전체 목록 ({len(poi_df)}건)</h4>
        {_df_to_html(poi_df)}
        """

    per_hotel_df = _attach_comp_meta_to_summary(
        compute_per_hotel_summary(comp_snap_df), comp_df, tables
    ) if comp_snap_df is not None else pd.DataFrame()
    comp_disp = comp_df[["입력숙소명", "구글매칭명", "비고"]] if (comp_df is not None and not comp_df.empty) else pd.DataFrame()
    cal_matrix_html = ""
    avg_kpi_html = ""
    if comp_snap_df is not None and not comp_snap_df.empty:
        avg_cards = []
        piv_list = []
        if "기준인원" in comp_snap_df.columns:
            for ad_v, grp_ad in comp_snap_df.groupby("기준인원", sort=True):
                wd_g = grp_ad[grp_ad["요일구분"] == "평일(일~목)"]
                we_g = grp_ad[grp_ad["요일구분"] == "주말(금·토)"]
                wd_v = wd_g["노출판매가(원)"].dropna()
                we_v = we_g["노출판매가(원)"].dropna()
                wd_a = float(wd_v.mean()) if not wd_v.empty else 0.0
                we_a = float(we_v.mean()) if not we_v.empty else (wd_a * 1.35 if wd_a > 0 else 0.0)
                wd_o = float((wd_g["예약상태"] == "마감/미노출").mean() * 100.0) if not wd_g.empty else 0.0
                we_o = float((we_g["예약상태"] == "마감/미노출").mean() * 100.0) if not we_g.empty else 0.0
                avg_cards.append(
                    f'<div class="kpi"><span>{int(ad_v)}인 전체 평균</span>'
                    f'<b>평일 {wd_a:,.0f}원 / 주말 {we_a:,.0f}원</b>'
                    f'<small>전량마감 평일 {wd_o:.1f}% · 주말 {we_o:.1f}%</small></div>'
                )
                piv = grp_ad.pivot_table(index="체크인일자", columns="경쟁숙소", values="노출판매가(원)", aggfunc="first", dropna=False)
                for col in piv.columns:
                    piv[col] = pd.to_numeric(piv[col], errors="coerce").apply(lambda v: f"{int(round(v)):,}" if pd.notna(v) else "매진/미판매")
                piv_list.append(f"<h4>{int(ad_v)}인 기준 일자별 판매가 매트릭스 (전체, 원)</h4>{_df_to_html(piv.reset_index())}")
        else:
            piv = comp_snap_df.pivot_table(index="체크인일자", columns="경쟁숙소", values="노출판매가(원)", aggfunc="first", dropna=False)
            for col in piv.columns:
                piv[col] = pd.to_numeric(piv[col], errors="coerce").apply(lambda v: f"{int(round(v)):,}" if pd.notna(v) else "매진/미판매")
            piv_list.append(f"<h4>일자별 판매가 매트릭스 (전체, 원)</h4>{_df_to_html(piv.reset_index())}")
        if avg_cards:
            avg_kpi_html = f'<div class="kpi-grid">{"".join(avg_cards)}</div>'
        cal_matrix_html = "".join(piv_list)

    sec4_html = f"""
    <h4>등록된 Comp Set 목록</h4>
    {_df_to_html(comp_disp)}
    <h4>인원 기준별 전체 평균 ADR · 전량마감률</h4>
    {avg_kpi_html or "<p class='empty'>수집된 데이터가 없습니다.</p>"}
    <h4>숙소별 평일 · 주말 ADR 및 전량마감률 · 만실임박</h4>
    {_df_to_html(per_hotel_df)}
    {cal_matrix_html}
    """

    sec5_html = "<p class='empty'>수지 시뮬레이터 데이터가 없습니다.</p>"
    if sim_summary:
        sim_detail_df = pd.DataFrame([
            {"구분": "임차면적 / 계약기간", "내용": f"{sim_summary.get('임차면적(평)', 0)}평 / {sim_summary.get('임차계약기간(년)', '-')}년"},
            {"구분": "보증금 / 월 임대료", "내용": f"{sim_summary.get('임대보증금(만원)', 0):,.0f}만원 / {sim_summary.get('월임대료_관리비(만원)', 0):,.0f}만원"},
            {"구분": "초기 CAPEX / 회수기간", "내용": f"{sim_summary.get('초기CAPEX(만원)', 0):,.0f}만원 / {sim_summary.get('CAPEX회수기간(년)', 0)}년"},
            {"구분": "객실 구성", "내용": f"도미토리 {sim_summary.get('도미토리베드수', 0)}베드 + 프라이빗룸 {sim_summary.get('프라이빗룸실수', 0)}실"},
            {"구분": "월 총매출 / 순매출(OTA후)", "내용": f"{sim_summary.get('월총매출(만원)', 0):,.1f}만원 / {sim_summary.get('월순매출_OTA차감후(만원)', 0):,.1f}만원"},
            {"구분": "월 총운영비(임대·인건·변동)", "내용": f"{sim_summary.get('월총운영비(만원)', 0):,.1f}만원"},
            {"구분": "월 영업현금흐름(EBITDA)", "내용": f"{sim_summary.get('월영업현금흐름_EBITDA(만원)', 0):,.1f}만원 (BEP 가동률 {sim_summary.get('BEP가동률(%)', 0)}%)"},
        ])
        sec5_html = f"""
        <div class="kpi-grid">
            <div class="kpi"><span>객실 구성</span><b>도미 {sim_summary.get('도미토리베드수', 0)}베드 + 프라이빗 {sim_summary.get('프라이빗룸실수', 0)}실</b><small>임차 {sim_summary.get('임차면적(평)', 0)}평</small></div>
            <div class="kpi"><span>가중평균 ADR / OCC</span><b>{sim_summary.get('실판매가중평균ADR(원)', 0):,.0f} 원</b><small>OCC {sim_summary.get('통합OCC(%)', 0)}% (BEP {sim_summary.get('BEP가동률(%)', 0)}%)</small></div>
            <div class="kpi"><span>월 총매출 / 순매출</span><b>{sim_summary.get('월총매출(만원)', 0):,.0f} 만원</b><small>OTA 후 {sim_summary.get('월순매출_OTA차감후(만원)', 0):,.0f} 만원</small></div>
            <div class="kpi"><span>월 EBITDA / 회수기간</span><b>{sim_summary.get('월영업현금흐름_EBITDA(만원)', 0):,.0f} 만원</b><small>Payback {sim_summary.get('CAPEX회수기간(년)', 0)}년 (CAPEX {sim_summary.get('초기CAPEX(만원)', 0):,.0f}만)</small></div>
        </div>
        <h4>임대차 및 수지 총괄 요약</h4>
        {_df_to_html(sim_detail_df)}
        <h4>상품별 · 요일별 매출 기여도</h4>
        {_df_to_html(breakdown_df if breakdown_df is not None else pd.DataFrame())}
        """

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<title>호스텔 시장조사 및 수지검토 보고서 ({today_str})</title>
<style>
  body {{ font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; color: #0F172A; margin: 24px; line-height: 1.5; }}
  .toolbar {{ background: #EFF6FF; border: 1px solid #BFDBFE; padding: 12px 16px; border-radius: 10px; margin-bottom: 18px; display: flex; justify-content: space-between; align-items: center; }}
  .print-btn {{ background: #2563EB; color: #fff; border: none; padding: 9px 18px; border-radius: 8px; font-weight: 700; cursor: pointer; font-size: 14px; }}
  .header {{ background: linear-gradient(135deg, #0F172A, #1E3A8A); color: #fff; padding: 18px 24px; border-radius: 12px; margin-bottom: 20px; }}
  .header h1 {{ margin: 0; font-size: 20px; }}
  .header p {{ margin: 4px 0 0; font-size: 12px; color: #DBEAFE; }}
  h2 {{ font-size: 16px; border-left: 4px solid #2563EB; padding-left: 10px; margin-top: 24px; color: #1E3A8A; }}
  h4 {{ font-size: 13px; margin: 14px 0 6px; color: #334155; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 10px 0; }}
  .kpi {{ border: 1px solid #CBD5E1; border-radius: 8px; padding: 10px 12px; background: #F8FAFC; }}
  .kpi span {{ display: block; font-size: 11px; color: #64748B; }}
  .kpi b {{ display: block; font-size: 14px; color: #0F172A; margin-top: 2px; }}
  .kpi small {{ display: block; font-size: 11px; color: #475569; margin-top: 2px; }}
  .report-table {{ width: 100%; border-collapse: collapse; font-size: 11px; margin-bottom: 12px; }}
  .report-table th {{ background: #F1F5F9; border: 1px solid #CBD5E1; padding: 6px; text-align: left; font-weight: 700; }}
  .report-table td {{ border: 1px solid #E2E8F0; padding: 5px 6px; }}
  .note {{ font-size: 12px; background: #F8FAFC; padding: 8px 10px; border-radius: 6px; border: 1px solid #E2E8F0; }}
  .empty {{ font-size: 12px; color: #64748B; }}
  @media print {{
    .no-print {{ display: none !important; }}
    body {{ margin: 10mm; }}
    h2 {{ page-break-after: avoid; }}
    .kpi-grid {{ page-break-inside: avoid; }}
    tr {{ page-break-inside: avoid; }}
  }}
</style>
</head>
<body>
  <div class="toolbar no-print">
    <span>📄 <b>인쇄 / PDF 저장 안내:</b> 오른쪽 버튼을 누르신 뒤 프린터 대상에서 <b>'PDF로 저장'</b>을 선택하시면 깔끔한 PDF 파일로 저장됩니다.</span>
    <button class="print-btn" onclick="window.print()">🖨️ 인쇄 / PDF로 저장</button>
  </div>
  <div class="header">
    <h1>🏨 호스텔 시장조사 및 수지검토 통합 보고서</h1>
    <p>작성일자: {today_str} | 건축물대장 인허가 · 상권/숙박 전체 · Comp Set · 마스터리스 수지 종합</p>
  </div>

  <h2>1. 용도변경 인허가 · 물리적 진단</h2>
  {sec1_html}

  <h2>2. 역세권 · 상권 및 반경 내 경쟁 숙박 (전체)</h2>
  {sec2_html}

  <h2>3. 직접 경쟁군(Comp Set) ADR · 전량마감률 · 일자별 판매가</h2>
  {sec4_html}

  <h2>4. 임차(마스터리스) 정밀 수지 검토</h2>
  {sec5_html}
</body>
</html>"""
