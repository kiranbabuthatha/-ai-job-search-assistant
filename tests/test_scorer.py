from jobagent.scorer import extract


def test_long_requirements_are_not_cut_off():
    needs = "\n".join(f"- You have solid experience with requirement number {n}, shown in earlier roles and projects." for n in range(40))
    text = f"Intro\nYour role\n- Do things\nRequirements\n{needs}\nBenefits\n- Free fruit"
    assert "requirement number 39" in extract(text) and "Free fruit" not in extract(text)
