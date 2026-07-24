def test_package_imports() -> None:
    import personal_agent

    assert personal_agent.__package__ == "personal_agent"
