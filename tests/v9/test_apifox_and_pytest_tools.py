"""TDD：apifox.export_folder、test.run_pytest 与 code_runner 工作区产物同步。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jagent.pes.adapters.apifox_tools import build_apifox_export_bundle
from jagent.pes.adapters.mcp import extract_mcp_result
from jagent.pes.adapters.pytest_tool import build_pytest_runner_bundle
from jagent.pes.auth import CredentialStore
from jagent.pes.environments import EnvironmentStore
from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.model import ScriptedModel
from jagent.pes.subagents.coderunner import build_coderunner_bundle


class _MockApifoxHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        req = json.loads(raw.decode("utf-8"))
        method = req.get("method", "")
        req_id = req.get("id", 1)
        params = req.get("params") or {}

        if method == "initialize":
            result: dict[str, object] = {
                "protocolVersion": "2025-06-18",
                "serverInfo": {"name": "mock-apifox", "version": "1.0"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            result = {"tools": []}
        elif method == "tools/call":
            args = params.get("arguments") or {}
            apifox_method = args.get("method")
            apifox_params = args.get("params") or {}
            if apifox_method == "listEndpointFolders":
                payload: object = {
                    "success": True,
                    "data": [
                        {
                            "id": 52001072,
                            "name": "green-sketch",
                            "parentId": 0,
                            "children": ["apiDetailFolder.52451929", "apiDetailFolder.52373355"],
                        },
                        {
                            "id": 52451929,
                            "name": "CompanyProductController",
                            "parentId": 52001072,
                            "children": ["apiDetail.101", "apiDetail.102"],
                        },
                        {
                            "id": 52373355,
                            "name": "CompanyPaymentController",
                            "parentId": 52001072,
                            "children": ["apiDetail.201"],
                        },
                    ],
                }
            elif apifox_method == "listEndpoints":
                fid = apifox_params.get("folderId")
                if fid == 52451929:
                    items = [
                        {
                            "id": 101,
                            "name": "查询商品列表",
                            "method": "get",
                            "path": "/api/products",
                            "folderId": 52451929,
                        },
                        {
                            "id": 102,
                            "name": "创建商品",
                            "method": "post",
                            "path": "/api/products",
                            "folderId": 52451929,
                        },
                    ]
                elif fid == 52373355:
                    items = [
                        {
                            "id": 201,
                            "name": "发起支付",
                            "method": "post",
                            "path": "/api/payments",
                            "folderId": 52373355,
                        },
                    ]
                else:
                    items = []
                payload = {"items": items, "meta": {"total": len(items)}}
            else:
                payload = {}
            result = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}
        else:
            result = {}

        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def test_apifox_export_folder_recursively_exports_md_and_json(tmp_path: Path) -> None:
    """apifox.export_folder 应自动递归子目录拉取接口并落盘为 Markdown 文档。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockApifoxHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        creds = CredentialStore(tmp_path / "credentials.json", env={})
        envs = EnvironmentStore(tmp_path / "environments.json", credentials=creds)
        envs.upsert(
            env_id="Apifox",
            name="Apifox",
            url=f"http://127.0.0.1:{port}/mcp",
            auth_type="none",
        )
        bundle = build_apifox_export_bundle(envs)
        ws = tmp_path / "ws"
        ws.mkdir()

        res = bundle.fn(
            {"project_id": 5928245, "folder_id": 52001072, "output_path": "green_sketch_apis.md"},
            ws,
            30.0,
        )
        assert res.ok is True, res
        assert res.data["total"] == 3
        assert len(res.data["folders_scanned"]) >= 2
        assert len(res.data["sample_endpoints"]) == 3
        md_text = (ws / "green_sketch_apis.md").read_text(encoding="utf-8")
        assert "查询商品列表" in md_text and "/api/products" in md_text
        assert "发起支付" in md_text and "/api/payments" in md_text
    finally:
        server.shutdown()
        server.server_close()


def test_extract_mcp_result_handles_text_json_forms() -> None:
    envelope = {"content": [{"type": "text", "text": json.dumps({"success": True, "data": [{"id": 1}]})}]}
    assert extract_mcp_result(envelope) == (True, [{"id": 1}], None, "")

    bare_list = {"content": [{"type": "text", "text": json.dumps([{"id": 2}])}]}
    assert extract_mcp_result(bare_list) == (True, [{"id": 2}], None, "")

    failed = {"content": [{"type": "text", "text": json.dumps({"success": False, "message": "bad token"})}]}
    ok, data, code, message = extract_mcp_result(failed)
    assert ok is False and data is None and code == "tool_exception" and "bad token" in message


def test_run_pytest_parses_junit_xml_and_injects_credential_env(tmp_path: Path) -> None:
    """test.run_pytest 应安全注入凭据环境变量、解析 JUnit XML 用例详情，且不泄露明文密钥。"""
    creds = CredentialStore(tmp_path / "credentials.json", env={})
    creds.upsert(cred_id="api_cred", name="API Cred", scheme="bearer", secret="secret-tok")

    bundle = build_pytest_runner_bundle(creds)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "test_sample_api.py").write_text(
        (
            "import os\n"
            "def test_env_injected():\n"
            "    assert os.environ['TARGET_BASE_URL'] == 'http://127.0.0.1:9999'\n"
            "    assert os.environ['TARGET_AUTH_VALUE'] == 'Bearer secret-tok'\n"
            "def test_deliberate_fail():\n"
            "    assert 1 == 2\n"
        ),
        encoding="utf-8",
    )

    res = bundle.fn(
        {
            "target": "test_sample_api.py",
            "base_url": "http://127.0.0.1:9999",
            "credential_id": "api_cred",
            "report_path": "api_report.md",
        },
        ws,
        60.0,
    )
    assert res.ok is True, res
    assert res.data["total"] == 2
    assert res.data["passed"] == 1
    assert res.data["failed"] == 1
    assert res.data["passed_all"] is False
    report = (ws / "api_report.md").read_text(encoding="utf-8")
    assert "test_env_injected" in report and "test_deliberate_fail" in report
    assert "secret-tok" not in report
    assert "secret-tok" not in json.dumps(res.data, ensure_ascii=False)


def test_run_pytest_rejects_path_traversal(tmp_path: Path) -> None:
    """test.run_pytest 禁止路径穿越出 workspace。"""
    creds = CredentialStore(tmp_path / "credentials.json", env={})
    bundle = build_pytest_runner_bundle(creds)
    ws = tmp_path / "ws"
    ws.mkdir()
    res = bundle.fn({"target": "../../outside.py"}, ws, 30.0)
    assert res.ok is False
    assert res.error_code == "sandbox_denied"


def test_coderunner_syncs_output_files_to_workspace(tmp_path: Path) -> None:
    """code_runner 写到 outputs/ 的文件应同步回当前会话 workspace，供下游 test.run_pytest 直接运行。"""
    action = {
        "action": "run",
        "script_path": "gen.py",
        "code": (
            "from pathlib import Path\n"
            "Path('outputs').mkdir(exist_ok=True)\n"
            "Path('outputs/test_generated.py').write_text('def test_ok():\\n    assert True\\n', encoding='utf-8')\n"
            "Path('outputs/result.json').write_text('{\"ok\": true}', encoding='utf-8')\n"
        ),
        "final": True,
        "answer": "generated test",
    }
    artifacts = ArtifactStore(tmp_path / "artifacts")
    bundle = build_coderunner_bundle(ScriptedModel([action]), artifacts)
    ws = tmp_path / "ws"
    ws.mkdir()

    res = bundle.fn({"goal": "生成测试脚本"}, ws, 30.0)
    assert res.ok is True, res
    assert (ws / "test_generated.py").is_file()
    assert "def test_ok():" in (ws / "test_generated.py").read_text(encoding="utf-8")
    assert "test_generated.py" in res.data.get("workspace_files", [])
