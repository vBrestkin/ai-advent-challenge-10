import json
from pathlib import Path

import yaml


WORKSHOP = Path(__file__).resolve().parents[1]
OPS = WORKSHOP / "ops"


def test_the_monitoring_stack_uses_private_ports_and_persistent_data():
    configuration = yaml.safe_load((OPS / "compose.monitoring.yaml").read_text())
    services = configuration["services"]
    for service, volume, port in [
        ("grafana", "grafana_data", "3000"),
        ("prometheus", "prometheus_data", "9090"),
    ]:
        assert services[service]["ports"] == [f"127.0.0.1:{port}:{port}"]
        assert any(mount.startswith(f"{volume}:") for mount in services[service]["volumes"])
    observer = services["observer"]
    assert observer["command"] == ["python", "-m", "career_observer", "run"]
    assert "ports" not in observer
    assert "observer_data:/data/observer" in observer["volumes"]
    assert observer["environment"]["SMTP_HOST"] == "${SMTP_HOST:-}"
    assert services["grafana"]["environment"]["GF_SECURITY_ADMIN_PASSWORD__FILE"] == "/run/secrets/grafana_admin_password"
    assert services["grafana"]["environment"]["GF_AUTH_ANONYMOUS_ORG_ROLE"] == "Viewer"


def test_internal_metrics_are_rejected_before_the_caddy_proxy_and_static_site():
    caddy = (OPS / "Caddyfile").read_text()
    private = "@monitoring path /metrics /metrics/* /internal /internal/*"
    reject = 'respond @monitoring "Not found" 404'
    assert caddy.index(private) < caddy.index(reject) < caddy.index("handle @backend") < caddy.index("file_server")


def test_prometheus_scrapes_the_api_and_grafana_displays_traffic_cost_and_failures():
    monitoring = OPS / "monitoring"
    scrape = yaml.safe_load((monitoring / "prometheus.yml").read_text())["scrape_configs"]
    assert len(scrape) == 1
    assert scrape[0]["metrics_path"] == "/metrics"
    assert scrape[0]["static_configs"] == [{"targets": ["api:8000"]}]
    dashboard = json.loads((monitoring / "grafana" / "dashboards" / "career-workshop.json").read_text())
    expressions = [target["expr"] for panel in dashboard["panels"] for target in panel["targets"]]
    combined = "\n".join(expressions)
    for metric in ["career_requests_total", "career_request_duration_seconds_bucket",
                   "career_model_cost_rub_total", "career_tool_calls_total"]:
        assert metric in combined
    assert '$scope' in combined
