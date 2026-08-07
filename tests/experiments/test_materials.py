from pathlib import Path

from personal_agent.experiments.materials import ExperimentPlanMaterialStore


def test_material_store_is_content_addressed_and_revalidates_hash(tmp_path: Path) -> None:
    store = ExperimentPlanMaterialStore(tmp_path / "materials")
    material = {"plan": "fixed", "commands": ["test"]}
    digest = store.put("experiment-1", material)

    assert store.put("experiment-1", material) == digest
    assert store.get("experiment-1", digest) == material
