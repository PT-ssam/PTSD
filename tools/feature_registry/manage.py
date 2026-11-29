#!/usr/bin/env python3
"""기준 기능 목록(JSON 원장)의 분류·번호·변경 후보를 관리한다.

처리 흐름: scan으로 변경 후보 확인 → PM 검토 → apply로 번호 확정 → export로 목록 생성.
기존 ID는 식별자이므로 이름·코드 위치가 바뀌어도 유지한다. 새 API 한 개를 새 기능
하나로 단정하지 않으며, scan은 후보만 만든다. apply는 검토된 결정만 반영한다.
Python 표준 라이브러리만 사용하고 분석 대상 제품 코드는 import/실행하지 않는다.
"""
import argparse
import ast
import copy
import csv
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

# 현재 작업 디렉터리와 관계없이 tools/feature_registry/의 두 단계 위를 기준으로 한다.
HERE = Path(__file__).resolve().parents[2]
ID_RE = re.compile(r"^(FR|NFR)-(\d{2})(\d{2})$")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, data):
    """중간에 실패해도 기존 목록이 잘리지 않도록 같은 폴더의 임시 파일로 교체한다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def safe_path(value):
    """코드 근거가 저장소 안의 상대 경로만 가리키도록 경로 이탈을 차단한다."""
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError("코드 경로는 비어 있지 않은 POSIX 상대 경로여야 합니다.")
    p = PurePosixPath(value)
    if p.is_absolute() or any(x in {"..", ".git"} for x in p.parts) or str(p) != value:
        raise ValueError(f"허용하지 않는 코드 경로: {value}")
    return value


def validate(registry, rules):
    """ID·고정 키·분류·코드 근거·다음 번호를 서로 대조한다. 제품 동작 검사는 아니다."""
    if registry.get("schema_version") != 1 or rules.get("schema_version") != 1:
        raise ValueError("지원하지 않는 원장/규칙 버전입니다.")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", registry.get("repository", "")):
        raise ValueError("저장소 이름 오류")
    if not re.fullmatch(r"[0-9a-f]{40}", registry.get("reviewed_commit", "")):
        raise ValueError("reviewed_commit은 전체 커밋 SHA여야 합니다.")
    seen_ids, seen_keys, maxima = set(), set(), {}
    for r in registry["requirements"]:
        match = ID_RE.fullmatch(r.get("id", ""))
        if not match or match[3] == "00":
            raise ValueError(f"ID 형식 오류: {r.get('id')}")
        kind, group, seq = match[1], match[2], int(match[3])
        if (kind, group) != (r.get("kind"), r.get("group")):
            raise ValueError(f"ID와 분류 불일치: {r['id']}")
        if group not in rules[kind.lower() + "_groups"]:
            raise ValueError(f"미정의 업무/품질 분류: {group}")
        if r["id"] in seen_ids or not r.get("key") or r["key"] in seen_keys:
            raise ValueError("ID 또는 내부 키 중복/누락")
        seen_ids.add(r["id"])
        seen_keys.add(r["key"])
        if r.get("status") not in {"active", "retired"}:
            raise ValueError("상태는 active 또는 retired여야 합니다.")
        for field in ("name", "description", "implementation"):
            if not isinstance(r.get(field), str) or not r[field].strip():
                raise ValueError(f"{r['id']}: {field} 누락")
        if not isinstance(r.get("evidence"), list) or not r["evidence"]:
            raise ValueError(f"{r['id']}: 코드 근거 누락")
        for evidence in r["evidence"]:
            safe_path(evidence["path"])
            if not isinstance(evidence.get("symbol"), str) or not evidence["symbol"].strip():
                raise ValueError("함수/경로 근거가 필요합니다.")
        if not re.fullmatch(r"[0-9a-f]{40}", r.get("source_commit", "")):
            raise ValueError("source_commit 오류")
        maxima[kind, group] = max(maxima.get((kind, group), 0), seq)
    # retired 항목도 maxima에 포함한다. 기능을 폐기해도 그 번호는 다시 쓰지 않는다.
    # 100은 '01~99 소진' 표시로만 허용하며 실제 ID 발급은 apply에서 중단한다.
    for kind in ("FR", "NFR"):
        for group, next_no in registry["next_numbers"][kind].items():
            if group not in rules[kind.lower() + "_groups"] or type(next_no) is not int:
                raise ValueError("번호 카운터 분류/타입 오류")
            if not maxima.get((kind, group), 0) < next_no <= 100:
                raise ValueError("다음 번호는 기존·폐기 번호보다 커야 하고 100 이하여야 합니다.")
    for (kind, group), maximum in maxima.items():
        if registry["next_numbers"].get(kind, {}).get(group, 0) <= maximum:
            raise ValueError("번호 카운터 누락 또는 과거 번호 재사용")
    for rule in rules["rules"]:
        for field in ("path_regex", "symbol_regex"):
            if field in rule:
                re.compile(rule[field])
        if rule.get("kind") is not None and rule.get("group") not in rules[rule["kind"].lower() + "_groups"]:
            raise ValueError("자동 분류 규칙의 분류 오류")


def classify(path, symbol, rules):
    """위에서 처음 일치한 규칙을 분류 초안으로 반환한다. PM 확정값과 구분한다.

    여러 업무가 섞인 proposals.py 등은 파일 경로만으로 분류하면 틀릴 수 있다.
    따라서 구체적인 API·심벌 규칙을 일반적인 폴더 규칙보다 앞에 둔다.
    kind/group이 None이면 임의로 번호를 붙이지 않고 미분류로 남긴다.
    """
    for rule in rules["rules"]:
        if "path_regex" in rule and not re.search(rule["path_regex"], path):
            continue
        if "symbol_regex" in rule and not re.search(rule["symbol_regex"], symbol):
            continue
        return {"kind": rule.get("kind"), "group": rule.get("group"),
                "reason": rule.get("reason", "명시적 코드 경로·심벌 규칙. 확정 전 검토 필요")}
    return {"kind": None, "group": None, "reason": "분류 규칙 없음. 사람이 업무 단위 확인"}


def validate_transition(before, after):
    """직접 원장을 편집한 PR도 기존 번호 삭제·바꿔치기·카운터 회귀를 허용하지 않는다."""
    current = {r['key']: r for r in after['requirements']}
    for old in before['requirements']:
        new = current.get(old['key'])
        if new is None:
            raise ValueError('기존 항목을 지우지 말고 retire 처리하세요: ' + old['id'])
        if any(old[k] != new[k] for k in ('id', 'kind', 'group')):
            raise ValueError('기존 ID·분류 변경 금지: ' + old['id'])
        if old['status'] == 'retired' and new['status'] != 'retired':
            raise ValueError('폐기 ID 재활성화 금지')
    for kind, counters in before['next_numbers'].items():
        for group, number in counters.items():
            if after['next_numbers'].get(kind, {}).get(group, 0) < number:
                raise ValueError('번호 카운터 회귀 금지')
    old_keys = {r['key'] for r in before['requirements']}
    for r in after['requirements']:
        if r['key'] not in old_keys and int(r['id'][-2:]) < before['next_numbers'].get(r['kind'], {}).get(r['group'], 1):
            raise ValueError('과거에 예약·소진된 번호를 새 항목에 사용할 수 없습니다.')


def git(root, *args):
    """셸 해석 없이 Git만 호출한다. 외부 입력을 셸 명령 문자열에 끼워 넣지 않는다."""
    result = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    return result.stdout


def resolve(root, ref):
    """브랜치·커밋 표현을 실제 전체 SHA로 고정해 비교 도중의 기준 변화를 줄인다."""
    if not re.fullmatch(r"[A-Za-z0-9_./~^{}-]+", ref) or ref.startswith("-"):
        raise ValueError("올바르지 않은 Git ref")
    return git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def entries(path, text):
    """API·JS export·Vue route의 정적 후보와 분석 한계를 반환한다.

    Python은 AST로 문자열 라우트와 APIRouter의 정적 prefix를 읽는다. Java·JS는
    제한된 패턴만 읽는다. 런타임 조립 경로, router 중첩 결합, 함수 본문의 의미는
    완전히 알 수 없으므로 경고·파일 변경 목록을 함께 남긴다.
    """
    found, warnings = set(), []
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
            prefixes = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                    fn = node.value.func
                    name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
                    if name == "APIRouter":
                        prefix = next((k.value for k in node.value.keywords if k.arg == "prefix"), None)
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                prefixes[target.id] = prefix.value if isinstance(prefix, ast.Constant) and isinstance(prefix.value, str) else ""
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for dec in node.decorator_list:
                    if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                        continue
                    method = dec.func.attr.lower()
                    if method not in {"get", "post", "put", "patch", "delete", "websocket", "head", "options"}:
                        continue
                    arg = dec.args[0] if dec.args else next((k.value for k in dec.keywords if k.arg in {"path", "route"}), None)
                    if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
                        warnings.append(f"{path}:{node.lineno} 동적 라우트 수동 검토")
                        continue
                    owner = dec.func.value.id if isinstance(dec.func.value, ast.Name) else ""
                    found.add(method.upper() + " " + prefixes.get(owner, "") + arg.value)
        except SyntaxError:
            warnings.append(f"{path}: Python 구문 분석 실패. 파일 변경 검토 필요")
    elif path.endswith(".java"):
        header = text.split("public class", 1)[0]
        prefix = re.search(r'@RequestMapping\(\s*(?:value\s*=\s*)?"([^"\n]*)"', header)
        prefix = prefix[1] if prefix else ""
        for m in re.finditer(r'@(Get|Post|Put|Patch|Delete|Request)Mapping\s*(?:\((.*?)\))?', text, re.S):
            if m[1] == "Request":
                warnings.append(f"{path}: RequestMapping의 복합 조건은 수동 검토")
                continue
            literal = re.search(r'(?:path\s*=\s*|value\s*=\s*)?"([^"\n]*)"', m[2] or "")
            if m[2] and not literal:
                warnings.append(f"{path}: 동적 Java 매핑 수동 검토")
                continue
            found.add(m[1].upper() + " " + prefix + (literal[1] if literal else ""))
    if path.endswith((".js", ".vue")):
        found.update("EXPORT " + n for n in re.findall(r'\bexport\s+(?:async\s+)?function\s+(\w+)\s*\(', text))
        found.update("ROUTE " + n for n in re.findall(r'\bpath\s*:\s*[\x27"]([^\x27"]+)[\x27"]', text))
    return found, warnings


def candidate(path, signature, rules, file_revision=None):
    """API 후보는 경로·진입점으로, FILE_CHANGE는 해당 파일의 변경 커밋까지 구분한다.

    FILE_CHANGE에 파일 경로만 쓰면 dismiss가 그 파일의 미래 변경까지 숨긴다.
    반대로 저장소 HEAD를 쓰면 무관한 파일의 커밋마다 제외한 후보가 다시 나타난다.
    따라서 해당 파일을 마지막으로 변경한 커밋을 쓴다. 같은 변경의 재검토는 같은 키,
    실제 파일 재수정·되돌리기는 새 키가 된다. FR/NFR 관리 번호 자체는 바꾸지 않는다.
    """
    parts = [path, signature]
    if signature == 'FILE_CHANGE':
        if not file_revision or not re.fullmatch(r'[0-9a-f]{40}', file_revision):
            raise ValueError('FILE_CHANGE 후보에는 파일의 변경 커밋 SHA가 필요합니다.')
        parts.append(file_revision)
    result = {"key": "code." + hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24],
              "path": path, "signature": signature, "suggestion": classify(path, signature, rules),
              "review_required": True}
    if signature == 'FILE_CHANGE':
        result['file_revision'] = file_revision
    return result


def scan(root, registry, rules, base=None, target="HEAD"):
    """두 Git 커밋을 비교해 기존 기능 영향과 신규·삭제 후보를 보고한다.

    파일 단위 연결은 보수적으로 보고한다. 연결 파일이 바뀌었다고 그 파일의 모든
    기능이 실제로 변경된 것은 아니다. 파일 이동·삭제도 기능을 자동 폐기하지 않는다.
    검토하지 않은 변경을 놓치지 않도록 기본 비교점은 마지막 검토 완료 커밋이다.
    """
    base = resolve(root, base or registry["reviewed_commit"])
    target = resolve(root, target)
    # NUL 구분을 써서 공백·탭을 포함한 파일명을 보존한다. rename은 구/신 경로 둘 다 읽는다.
    raw = git(root, "diff", "--name-status", "-z", "--find-renames", base, target).decode().split("\0")
    changes, index = [], 0
    while index < len(raw) and raw[index]:
        status, old = raw[index:index + 2]
        index += 2
        new = raw[index] if status.startswith(("R", "C")) else old
        index += int(status.startswith(("R", "C")))
        if any(new.startswith(p) and old.startswith(p) for p in rules["ignore_prefixes"]):
            continue
        if not (new.startswith("services/") or old.startswith("services/")):
            continue
        if any(re.search(pattern, new) and re.search(pattern, old)
               for pattern in rules.get('ignore_path_regex', [])):
            continue
        changes.append({"status": status, "old_path": old, "path": new})
    candidates, removed, warnings, impacted = [], [], [], {}
    for change in changes:
        old, new, status = change["old_path"], change["path"], change["status"]
        linked = [r for r in registry["requirements"] if any(e["path"] in {old, new} for e in r["evidence"])]
        for r in linked:
            impacted[r["id"]] = {"id": r["id"], "name": r["name"], "reason": "연결 파일 변경. 해당 기능의 의미 변경 여부는 검토 필요"}
        if not new.endswith(('.py', '.java', '.js', '.vue', '.ts', '.tsx', '.jsx', '.json', '.yaml', '.yml', '.md', '.sql')):
            warnings.append(new + ': 바이너리·기타 파일 변경. 내용 분석 없이 경로만 기록')
            continue
        before = "" if status == "A" else git(root, "show", f"{base}:{old}").decode("utf-8", errors="replace")
        after = "" if status == "D" else git(root, "show", f"{target}:{new}").decode("utf-8", errors="replace")
        previous, w1 = entries(old, before)
        current, w2 = entries(new, after)
        warnings.extend(w1 + w2)
        additions = current - previous
        candidates.extend(candidate(new, s, rules) for s in sorted(additions))
        removed.extend({"path": old, "signature": s, "review_required": True} for s in sorted(previous - current))
        # API가 없는 화면·처리 파일도 새 업무일 수 있다. 미연결 파일은 검토 후보로 남긴다.
        if not linked and not additions and status != "D":
            # HEAD 전체가 아니라 이 파일의 마지막 변경 시점에만 제외 결정을 묶는다.
            revision = git(root, 'log', '-1', '--format=%H', target, '--', new).decode().strip()
            candidates.append(candidate(new, "FILE_CHANGE", rules, file_revision=revision))
    dismissed = set(registry.get("dismissed_candidates", []))
    existing = {r["key"] for r in registry["requirements"]}
    candidates = [c for c in candidates if c["key"] not in dismissed | existing]
    return {"base": base, "target": target, "changes": changes, "impacted": list(impacted.values()),
            "candidates": candidates, "removed_entrypoints": removed, "warnings": sorted(set(warnings)),
            "limitation": "정적 API·export·route·파일 비교입니다. 기존 함수 본문 안의 신규 기능과 동적 라우트는 자동 확정하지 않습니다."}


def apply_decisions(registry, rules, decisions, commit, valid_paths=None):
    """PM이 확인한 결정을 복제본에 적용한다. 한 항목이라도 실패하면 전체 반영을 취소한다.

    add: 신규 번호 발급. update: 번호를 유지한 설명·근거 수정. retire: 번호를 보존한 폐기.
    dismiss: 보조 API 등 신규 기능이 아닌 후보 제외. acknowledge: 기능 변동 없는 검토 기록.
    이 함수는 저장하지 않는다. 모든 검증이 끝난 결과만 main에서 원자적으로 저장한다.
    """
    reg = copy.deepcopy(registry)
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("전체 커밋 SHA 필요")
    if not isinstance(decisions, list) or not decisions:
        raise ValueError("결정은 비어 있지 않은 JSON 배열이어야 합니다.")
    for decision in decisions:
        action = decision.get("action")
        if action == "add":
            required = {"action", "key", "kind", "group", "name", "description", "implementation", "evidence"}
            if not required <= decision.keys() or decision.keys() - required - {"notes"}:
                raise ValueError("add 필수 필드 누락 또는 알 수 없는 필드")
            if any(r["key"] == decision["key"] for r in reg["requirements"]):
                raise ValueError("이미 등록된 내부 키")
            kind, group = decision["kind"], decision["group"]
            if kind not in {"FR", "NFR"} or group not in rules[kind.lower() + "_groups"]:
                raise ValueError("업무/품질 분류 오류")
            # 목록 정렬/행 번호가 아니라 영구 카운터를 사용한다. 중간 빈 번호도 재사용하지 않는다.
            seq = reg["next_numbers"][kind].get(group, 1)
            if seq > 99:
                raise ValueError("해당 분류의 99개 번호가 소진되었습니다. 번호 체계 변경 검토 필요")
            r = {k: v for k, v in decision.items() if k != "action"}
            r.update(id=f"{kind}-{group}{seq:02d}", status="active", source_commit=commit,
                     history=[{"action": "add", "commit": commit}])
            r.setdefault("notes", "")
            reg["requirements"].append(r)
            reg["next_numbers"][kind][group] = seq + 1
        elif action in {"update", "retire"}:
            r = next((x for x in reg["requirements"] if x["id"] == decision.get("id")), None)
            if not r:
                raise ValueError("알 수 없는 기존 ID")
            allowed = {"name", "description", "implementation", "evidence", "notes"} if action == "update" else {"notes"}
            if decision.keys() - {"action", "id"} - allowed:
                raise ValueError("기존 ID·내부 키·업무 분류는 변경할 수 없습니다.")
            if r["status"] == "retired":
                raise ValueError("폐기된 항목은 수정하거나 재사용할 수 없습니다.")
            previous = {k: copy.deepcopy(r.get(k)) for k in allowed if k in decision}
            r.update({k: v for k, v in decision.items() if k in allowed})
            if action == "retire":
                r["status"] = "retired"
            r["source_commit"] = commit
            r["history"].append({"action": action, "commit": commit, "previous": previous})
        elif action == "dismiss":
            if set(decision) != {"action", "key", "reason"} or not decision["reason"].strip():
                raise ValueError("dismiss에는 key와 사유가 필요합니다.")
            if not isinstance(decision["key"], str) or not decision["key"].startswith("code."):
                raise ValueError("코드 후보 키 필요")
            dismissed = reg.setdefault("dismissed_candidates", [])
            if decision["key"] not in dismissed:
                dismissed.append(decision["key"])
                reg.setdefault("dismissal_history", []).append({**decision, "commit": commit})
        elif action == 'acknowledge':
            if set(decision) != {'action', 'reason'} or not isinstance(decision['reason'], str) or not decision['reason'].strip():
                raise ValueError('acknowledge에는 검토 사유가 필요합니다.')
            reg.setdefault('review_history', []).append({'commit': commit, 'reason': decision['reason']})
        else:
            raise ValueError("지원하지 않는 결정: " + str(action))
    # 신규·수정 근거는 대상 커밋의 실제 파일이어야 한다. 기존 폐기 항목의 삭제 파일은 허용한다.
    if valid_paths is not None:
        changed_keys = {d.get("key") for d in decisions if d.get("action") == "add"}
        changed_ids = {d.get("id") for d in decisions if d.get("action") == "update"}
        for r in reg["requirements"]:
            if r["key"] in changed_keys or r["id"] in changed_ids:
                for e in r["evidence"]:
                    if e["path"] not in valid_paths:
                        raise ValueError("대상 커밋에 없는 코드 근거: " + e["path"])
    validate(reg, rules)
    validate_transition(registry, reg)
    return reg


def csv_safe(value):
    """기능명 등을 CSV로 열었을 때 수식으로 실행되지 않게 위험한 시작 문자를 보호한다."""
    value = str(value)
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def md(value):
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def export(reg, rules, out):
    """기준 JSON에서 읽기용 MD·CSV를 생성한다. 생성 파일을 기준으로 역갱신하지 않는다."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    lines = ["# 기능·비기능 원장", "", f"기준 커밋: `{reg['reviewed_commit']}`", "",
             "코드 정적 확인 목록입니다. 운영·PoC·화면 구분은 구현 상태 열을 확인합니다.", ""]
    for kind in ("FR", "NFR"):
        rows = sorted((r for r in reg["requirements"] if r["kind"] == kind), key=lambda r: r["id"])
        header = ["ID", "내부 키", "업무 코드", "업무·품질 분류", "기능·요구사항명", "설명", "구현 구분", "원장 상태", "근거 파일", "함수·경로", "확인 사항", "코드 링크"]
        with (out / (kind + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            lines.extend(["## " + kind, "", "| ID | 업무·품질 분류 | 명칭 | 구현 구분 | 상태 |", "|---|---|---|---|---|"])
            for r in rows:
                e = r["evidence"]
                label = rules[kind.lower() + "_groups"][r["group"]]
                urls = "\n".join(f"https://github.com/{reg['repository']}/blob/{r['source_commit']}/{x['path']}" for x in e)
                writer.writerow([csv_safe(v) for v in [r["id"], r["key"], r["group"], label, r["name"], r["description"], r["implementation"], r["status"], "\n".join(x["path"] for x in e), "\n".join(x["symbol"] for x in e), r["notes"], urls]])
                lines.append("| " + " | ".join(md(v) for v in [r["id"], label, r["name"], r["implementation"], r["status"]]) + " |")
        lines.append("")
    (out / "INVENTORY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def report_markdown(report):
    """검토자가 볼 요약. JSON 보고서에 있는 코드 경로·후보 키를 그대로 추적할 수 있게 한다."""
    lines = ["# 기능 변경 검토", "", f"비교: `{report['base']}` → `{report['target']}`", "",
             report["limitation"], "", "## 연결된 기존 항목", ""]
    lines.extend(f"- {md(r['id'])}: {md(r['name'])}" for r in report["impacted"])
    lines.extend(["", "## 신규 후보 (자동 확정 아님)", "", "| 후보 키 | 코드 | 분류 초안 |", "|---|---|---|"])
    for c in report["candidates"]:
        s = c["suggestion"]
        lines.append(f"| {md(c['key'])} | {md(c['path'])}: {md(c['signature'])} | {md(s['kind'] or '미분류')} {md(s['group'] or '')} |")
    lines.extend(["", "## 삭제·이동 검토", ""])
    lines.extend(f"- {md(c['path'])}: {md(c['signature'])}" for c in report["removed_entrypoints"])
    lines.extend(["", "## 정적 분석 확인 사항", ""] + ["- " + md(w) for w in report["warnings"]])
    return "\n".join(lines) + "\n"


def main():
    """CLI 진입점. validate/export는 목록만 읽고, apply만 기준 JSON을 수정한다."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=HERE / "requirements/registry.json")
    parser.add_argument("--rules", type=Path, default=HERE / "requirements/classification_rules.json")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate")
    p.add_argument('--against', help='이전 Git 커밋의 원장과 ID 불변 규칙 대조')
    p.add_argument('--repo', type=Path, default=HERE)
    p = sub.add_parser("export")
    p.add_argument("--out", type=Path, default=HERE / "requirements/generated")
    p = sub.add_parser("scan")
    p.add_argument("--repo", type=Path, default=HERE)
    p.add_argument("--base")
    p.add_argument("--target", default="HEAD")
    p.add_argument("--out", type=Path, default=Path("feature-review"))
    p = sub.add_parser("apply")
    p.add_argument("--decisions", type=Path, required=True)
    p.add_argument("--repo", type=Path, default=HERE)
    p.add_argument("--target", default="HEAD")
    p.add_argument("--checkpoint", action="store_true", help="비교 범위 전체를 검토했을 때만 기준 커밋 갱신")
    args = parser.parse_args()
    reg, rules = read_json(args.registry), read_json(args.rules)
    validate(reg, rules)
    if args.command == "validate":
        if args.against:
            previous = resolve(args.repo, args.against)
            paths = set(git(args.repo, 'ls-tree', '-rz', '--name-only', previous).decode().split('\0'))
            path = args.registry.resolve().relative_to(args.repo.resolve()).as_posix()
            if path in paths:
                validate_transition(json.loads(git(args.repo, 'show', f'{previous}:{path}')), reg)
        print(f"유효한 원장: {len(reg['requirements'])}개")
    elif args.command == "export":
        export(reg, rules, args.out)
    elif args.command == "scan":
        result = scan(args.repo, reg, rules, args.base, args.target)
        args.out.mkdir(parents=True, exist_ok=True)
        write_json(args.out / "review.json", result)
        (args.out / "REVIEW.md").write_text(report_markdown(result), encoding="utf-8")
        print(f"변경 파일 {len(result['changes'])}, 기존 항목 {len(result['impacted'])}, 신규 후보 {len(result['candidates'])}")
    elif args.command == "apply":
        commit = resolve(args.repo, args.target)
        paths = set(git(args.repo, "ls-tree", "-rz", "--name-only", commit).decode().split("\0"))
        updated = apply_decisions(reg, rules, read_json(args.decisions), commit, paths)
        if args.checkpoint:
            # 이전 기준을 포함하는 이력만 전진시킨다. 누락 후보 검토 책임은 유지한다.
            git(args.repo, "merge-base", "--is-ancestor", reg["reviewed_commit"], commit)
            updated["reviewed_commit"] = commit
        write_json(args.registry, updated)
        print("원장 갱신 완료. 기존 ID를 유지했습니다.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"원장 처리 실패: {exc}")
