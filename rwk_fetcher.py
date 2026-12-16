import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import requests

BASE_URL = "https://www.rwk-onlinemelder.de/api/v1/public"
GAU_ID = 111
API_KEY = "fb31f003-cc0d-4f8b-9a1e-420c3fd993db"
HEADERS = {"RWK-API-KEY": API_KEY}


def _to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip().replace(",", ".")
    if not s or s.lower() == "null" or s == "-":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _parse_date(date_str: Optional[str]) -> Optional[datetime]:
    if not date_str:
        return None
    s = date_str.strip()[:10]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def _extract_club_name(team_name: str) -> str:
    return re.sub(r"\s+\d+$", "", team_name).strip()


def _matches_club(team_name: str, club_keywords: List[str]) -> bool:
    base = _extract_club_name(team_name).lower()
    return any(kw.strip().lower() in base for kw in club_keywords if kw.strip())


def _format_score(val: float) -> str:
    if abs(val - round(val)) < 0.001:
        return str(int(round(val)))
    return f"{val:.1f}".replace(".", ",")


def fetch_structure(session: requests.Session) -> List[Dict[str, Any]]:
    resp = session.get(f"{BASE_URL}/structure/{GAU_ID}", headers=HEADERS, timeout=20)
    resp.raise_for_status()
    data = resp.json().get("data") or []
    classes: List[Dict[str, Any]] = []

    for grp in data:
        group_id = grp.get("groupId")
        group_name = grp.get("groupName", "")
        is_archived = bool(grp.get("isArchived", False))
        for disc in grp.get("disciplines") or []:
            disc_id = disc.get("disciplineId")
            disc_name = disc.get("disciplineName", "")
            for cls in disc.get("classes") or []:
                classes.append({
                    "classId": cls.get("rwkId"),
                    "className": cls.get("className", ""),
                    "disciplineId": disc_id,
                    "disciplineName": disc_name,
                    "groupId": group_id,
                    "groupName": group_name,
                    "archiveGroupId": cls.get("archiveGroupId", 0),
                    "isArchived": is_archived,
                })
    return classes


def _fetch_competitions_turn(
    session: requests.Session, cls: Dict[str, Any], turn_param: str
) -> List[Dict[str, Any]]:
    url = (
        f"{BASE_URL}/completedcompetitions/{GAU_ID}/"
        f"{cls['disciplineId']}/{cls['groupId']}/{cls['classId']}/"
        f"{turn_param}/null/{cls['archiveGroupId']}/false"
    )
    resp = session.get(url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    data = resp.json().get("data") or []
    turns: List[Dict[str, Any]] = []

    for t in data:
        matches = []
        for m in t.get("turns") or []:
            name_obj = m.get("name") or {}
            rings_obj = m.get("rings") or {}
            pts_obj = (m.get("points") or {}).get("pointsTeam") or {}
            p1_raw = pts_obj.get("team1")
            p2_raw = pts_obj.get("team2")
            matches.append({
                "combinationId": m.get("combinationId"),
                "team1": name_obj.get("team1", ""),
                "team2": name_obj.get("team2", ""),
                "rings1": _to_float(rings_obj.get("team1")),
                "rings2": _to_float(rings_obj.get("team2")),
                "points1": int(p1_raw) if p1_raw is not None and str(p1_raw).lstrip("-").isdigit() else None,
                "points2": int(p2_raw) if p2_raw is not None and str(p2_raw).lstrip("-").isdigit() else None,
                "saved": bool(m.get("saved", False)),
                "checked": bool(m.get("checked", False)),
            })

        freilos = [str(f).strip() for f in (t.get("freilos") or []) if str(f).strip()]
        turns.append({
            "turnNumber": t.get("turnNumber", 0),
            "date": t.get("date", ""),
            "resultAvailable": bool(t.get("resultAvailable", False)),
            "checkComplete": bool(t.get("checkComplete", False)),
            "turns": matches,
            "freilos": freilos,
        })
    return turns


def fetch_competitions(session: requests.Session, cls: Dict[str, Any]) -> List[Dict[str, Any]]:
    initial = _fetch_competitions_turn(session, cls, "null")
    if len(initial) == 1 and initial[0]["turnNumber"] > 1:
        max_turn = initial[0]["turnNumber"]
        earlier: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_fetch_competitions_turn, session, cls, str(n)) for n in range(1, max_turn)]
            for fut in as_completed(futs):
                earlier.extend(fut.result())
        combined = {t["turnNumber"]: t for t in (earlier + initial)}
        return [combined[k] for k in sorted(combined.keys())]
    return initial


def fetch_match_details(
    session: requests.Session, combination_id: int, archive_group_id: int
) -> Dict[str, List[Dict[str, Any]]]:
    url = f"{BASE_URL}/competitiondetails/{GAU_ID}/{combination_id}/{archive_group_id}"
    resp = session.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    data = resp.json().get("data") or {}

    def parse_members(team_key: str) -> List[Dict[str, Any]]:
        members = ((data.get(team_key) or {}).get("teamMembers")) or []
        out = []
        for idx, obj in enumerate(members):
            score = _to_float(obj.get("score"))
            out.append({
                "passNo": int(obj.get("passNo") or 0),
                "firstName": str(obj.get("firstName") or "").strip(),
                "lastName": str(obj.get("lastName") or "").strip(),
                "score": score if score is not None else -1.0,
                "position": int(obj.get("position") or (idx + 1)),
            })
        return sorted(out, key=lambda x: x["position"])

    return {
        "team1Members": parse_members("team1"),
        "team2Members": parse_members("team2"),
    }


def calculate_table(turns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    stats: Dict[str, Dict[str, Any]] = {}

    def ensure(name: str) -> None:
        if name and name not in stats:
            stats[name] = {
                "team": name,
                "matches": 0,
                "pointsFor": 0,
                "pointsAgainst": 0,
                "totalRings": 0.0,
            }

    for turn in turns:
        for m in turn["turns"]:
            ensure(m["team1"])
            ensure(m["team2"])
            if m["checked"] and m["rings1"] is not None and m["rings2"] is not None:
                p1 = m["points1"] or 0
                p2 = m["points2"] or 0
                stats[m["team1"]]["matches"] += 1
                stats[m["team1"]]["pointsFor"] += p1
                stats[m["team1"]]["pointsAgainst"] += p2
                stats[m["team1"]]["totalRings"] += m["rings1"]

                stats[m["team2"]]["matches"] += 1
                stats[m["team2"]]["pointsFor"] += p2
                stats[m["team2"]]["pointsAgainst"] += p1
                stats[m["team2"]]["totalRings"] += m["rings2"]

    rows = list(stats.values())
    for r in rows:
        r["avgRings"] = (r["totalRings"] / r["matches"]) if r["matches"] > 0 else 0.0

    rows.sort(key=lambda r: (-r["pointsFor"], r["pointsAgainst"], -r["avgRings"], r["team"]))
    return rows


def collect_rwk_report_data(
    hv_year: int,
    club_display_name: str = "BSG Markt Nordheim",
    club_keywords: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Sammelt für das Hauptversammlungsjahr `hv_year` (z. B. 2027):
      - `previous_seasons`: Abgeschlossene Saisons aus (hv_year - 1), inkl. noch nicht archivierter aber beendeter Sommer-Saisons.
      - `current_seasons`: Laufende Saisons (Stand HV-Jahr) inkl. Tabelle, Wettkämpfe & Einzelergebnisse.
      - `club_shooters`: Alle gefundenen Schützen-Namen ("Nachname, Vorname") für den PDF-Abgleich.
      - `shooter_history`: Einzelstatistiken pro Schütze für die Website.
    """
    if club_keywords is None:
        club_keywords = ["markt nordheim"]

    prev_year = hv_year - 1
    session = requests.Session()
    all_classes = fetch_structure(session)

    candidate_classes: List[Dict[str, Any]] = []
    for cls in all_classes:
        if not cls["isArchived"]:
            candidate_classes.append(cls)
        else:
            gname = cls["groupName"]
            if str(prev_year) in gname or f"/{str(prev_year)[-2:]}" in gname:
                candidate_classes.append(cls)

    print(f"Lade {len(candidate_classes)} RWK-Klassen für {club_display_name}...")

    class_turns: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        fut_map = {pool.submit(fetch_competitions, session, cls): cls for cls in candidate_classes}
        for fut in as_completed(fut_map):
            cls = fut_map[fut]
            try:
                turns = fut.result()
                class_turns.append((cls, turns))
            except Exception as exc:
                print(f"Warnung bei {cls['className']}: {exc}")

    previous_entries: List[Dict[str, Any]] = []
    current_entries: List[Dict[str, Any]] = []
    known_shooters: set[str] = set()
    shooter_history: Dict[str, List[Dict[str, Any]]] = {}

    for cls, turns in class_turns:
        if not turns:
            continue

        teams_in_class = set()
        for t in turns:
            for m in t["turns"]:
                if m["team1"]:
                    teams_in_class.add(m["team1"])
                if m["team2"]:
                    teams_in_class.add(m["team2"])
            for f in t["freilos"]:
                teams_in_class.add(f)

        club_teams = [
            tm for tm in sorted(teams_in_class)
            if _matches_club(tm, club_keywords)
        ]
        if not club_teams:
            continue

        dates = [_parse_date(t["date"]) for t in turns]
        valid_dates = [d for d in dates if d is not None]
        max_year = max(valid_dates).year if valid_dates else None

        total_turns = len(turns)
        played_turns = sum(1 for t in turns if t["resultAvailable"])

        if cls["isArchived"] and max_year != prev_year:
            continue

        is_finished_prev_year = cls["isArchived"] or (
            total_turns > 0 and played_turns == total_turns and max_year == prev_year
        )

        table = calculate_table(turns)

        saved_club_matches = [
            (t, m)
            for t in turns
            for m in t["turns"]
            if m["saved"] and (m["team1"] in club_teams or m["team2"] in club_teams)
        ]

        details_by_comb: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            fut_det = {
                pool.submit(fetch_match_details, session, m["combinationId"], cls["archiveGroupId"]): m["combinationId"]
                for _, m in saved_club_matches
            }
            for fut in as_completed(fut_det):
                cid = fut_det[fut]
                try:
                    details_by_comb[cid] = fut.result()
                except Exception:
                    pass

        for team_name in club_teams:
            rank_idx = next((i for i, r in enumerate(table) if r["team"] == team_name), -1)
            row = table[rank_idx] if rank_idx >= 0 else None

            shooter_acc: Dict[int, Dict[str, Any]] = {}
            for t, m in saved_club_matches:
                det = details_by_comb.get(m["combinationId"])
                if not det:
                    continue
                if m["team1"] == team_name:
                    members = det["team1Members"]
                    opponent = m["team2"]
                elif m["team2"] == team_name:
                    members = det["team2Members"]
                    opponent = m["team1"]
                else:
                    continue

                for sh in members:
                    if sh["passNo"] <= 0 or sh["score"] <= 0.0:
                        continue
                    full_name = f"{sh['lastName']}, {sh['firstName']}".strip(", ")
                    known_shooters.add(full_name)
                    shooter_history.setdefault(full_name, []).append({
                        "season": cls["groupName"],
                        "discipline": cls["disciplineName"],
                        "className": cls["className"],
                        "date": t["date"],
                        "turnNumber": t["turnNumber"],
                        "team": team_name,
                        "opponent": opponent,
                        "score": sh["score"],
                        "scoreStr": _format_score(sh["score"]),
                        "isCurrent": not is_finished_prev_year,
                    })
                    if sh["passNo"] not in shooter_acc:
                        shooter_acc[sh["passNo"]] = {
                            "name": full_name,
                            "count": 1,
                            "total": sh["score"],
                            "best": sh["score"],
                        }
                    else:
                        shooter_acc[sh["passNo"]]["count"] += 1
                        shooter_acc[sh["passNo"]]["total"] += sh["score"]
                        shooter_acc[sh["passNo"]]["best"] = max(
                            shooter_acc[sh["passNo"]]["best"], sh["score"]
                        )

            shooters_ranked = sorted(
                [
                    {
                        "name": v["name"],
                        "count": v["count"],
                        "avg": v["total"] / v["count"],
                        "best": _format_score(v["best"]),
                    }
                    for v in shooter_acc.values()
                ],
                key=lambda x: -x["avg"],
            )

            entry = {
                "season": cls["groupName"],
                "discipline": cls["disciplineName"],
                "className": cls["className"],
                "teamName": team_name,
                "rank": (rank_idx + 1) if rank_idx >= 0 else None,
                "totalTeams": len(table),
                "matches": row["matches"] if row else 0,
                "totalTurns": total_turns,
                "playedTurns": played_turns,
                "pointsFor": row["pointsFor"] if row else 0,
                "pointsAgainst": row["pointsAgainst"] if row else 0,
                "avgRings": row["avgRings"] if row else 0.0,
                "shooters": shooters_ranked,
                "table": [
                    {
                        "team": r["team"],
                        "matches": r["matches"],
                        "pointsFor": r["pointsFor"],
                        "pointsAgainst": r["pointsAgainst"],
                        "avgRings": round(r["avgRings"], 2),
                    }
                    for r in table
                ],
                "matchList": [
                    {
                        "turnNumber": t["turnNumber"],
                        "date": t["date"],
                        "resultAvailable": t["resultAvailable"],
                        "team1": m["team1"],
                        "team2": m["team2"],
                        "rings1": _format_score(m["rings1"]) if m["rings1"] is not None else None,
                        "rings2": _format_score(m["rings2"]) if m["rings2"] is not None else None,
                        "points1": m["points1"],
                        "points2": m["points2"],
                        "details": {
                            "team1": [
                                {
                                    "name": f"{sh['lastName']}, {sh['firstName']}".strip(", ")
                                    if sh["lastName"].lower() != "nicht angetreten"
                                    else "- nicht angetreten -",
                                    "score": _format_score(sh["score"]) if sh["score"] >= 0 else "-",
                                }
                                for sh in details_by_comb[m["combinationId"]]["team1Members"]
                            ],
                            "team2": [
                                {
                                    "name": f"{sh['lastName']}, {sh['firstName']}".strip(", ")
                                    if sh["lastName"].lower() != "nicht angetreten"
                                    else "- nicht angetreten -",
                                    "score": _format_score(sh["score"]) if sh["score"] >= 0 else "-",
                                }
                                for sh in details_by_comb[m["combinationId"]]["team2Members"]
                            ],
                        }
                        if m["combinationId"] in details_by_comb
                        else None,
                    }
                    for t in turns
                    for m in t["turns"]
                    if m["team1"] == team_name or m["team2"] == team_name
                ],
            }

            if is_finished_prev_year:
                previous_entries.append(entry)
            else:
                current_entries.append(entry)

    for sh_name in shooter_history:
        shooter_history[sh_name].sort(key=lambda x: x["date"], reverse=True)

    sort_key = lambda e: (e["season"], e["discipline"], e["className"], e["teamName"])
    previous_entries.sort(key=sort_key)
    current_entries.sort(key=sort_key)

    return {
        "hv_year": hv_year,
        "prev_year": prev_year,
        "club_name": club_display_name,
        "previous_seasons": previous_entries,
        "current_seasons": current_entries,
        "club_shooters": sorted(known_shooters),
        "shooter_history": shooter_history,
    }


if __name__ == "__main__":
    jahr = int(input("Jahr der Hauptversammlung (z. B. 2027): ").strip() or "2027")
    res = collect_rwk_report_data(jahr)
    print(f"\n=== Abgeschlossene Saisons ({res['prev_year']}) ===")
    for e in res["previous_seasons"]:
        print(f"- {e['teamName']} ({e['season']} / {e['className']}): Platz {e['rank']}/{e['totalTeams']} | {e['pointsFor']}:{e['pointsAgainst']} Pkt | Ø {e['avgRings']:.2f}")
        for sh in e["shooters"][:3]:
            print(f"    • {sh['name']}: Ø {sh['avg']:.2f} ({sh['count']} WK, Best {sh['best']})")
    print(f"\n=== Aktuelle Saisons (Stand HV {res['hv_year']}) ===")
    for e in res["current_seasons"]:
        print(f"- {e['teamName']} ({e['season']} / {e['className']}): Platz {e['rank']}/{e['totalTeams']} ({e['playedTurns']}/{e['totalTurns']} Runden) | {e['pointsFor']}:{e['pointsAgainst']} Pkt | Ø {e['avgRings']:.2f}")
    print(f"\nGefundene RWK-Schützen für PDF-Abgleich: {len(res['club_shooters'])}")
