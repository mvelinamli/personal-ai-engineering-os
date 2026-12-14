from aios_daemon.api.errors import mask_paths


def test_mask_paths() -> None:
    assert mask_paths("/Users/x/.aios/routing_policy.yaml: boş") == "…/routing_policy.yaml: boş"
    assert mask_paths("a (/tmp/a/b.yaml) ve /var/c/d") == "a (…/b.yaml) ve …/d"
    assert mask_paths("oran 1/2 ve lab_experiments/x") == "oran 1/2 ve lab_experiments/x"
