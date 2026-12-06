"""Collaborator owners and collection-time ownership validation for every pytest suite."""

from enum import Enum

import pytest


class TestOwner(Enum):
    __test__ = False

    AARUSHISHAH_DB = "AarushiShah-db"
    ANDY_XU_DB = "andy-xu-db"
    ANKIT_DB = "ankit-db"
    ARNAVSINGHVI11 = "arnavsinghvi11"
    ARUNPRADEEP_DB = "arunpradeep-db"
    ASTEELE_DB = "asteele-db"
    BBQIU = "bbqiu"
    BHUPENDER_DB_ADMIN = "bhupender-db-admin"
    BILLIAM_WANG = "billiam-wang"
    CABSTEIN = "Cabstein"
    DAMIENCHIUADMIN_DB = "damienchiuadmin-db"
    DARMINGZHAO = "darmingzhao"
    DAVID_SIQI_LIU = "david-siqi-liu"
    DB_AUDIT = "db-audit"
    DMAKWANA = "dmakwana"
    DOCONTROL_GITHUB = "docontrol-github"
    EDWINHE03 = "Edwinhe03"
    GARGIEDLABADKAR_ADMIN = "gargiedlabadkar-admin"
    GHEC_SCIM_DB = "ghec-scim-db"
    GUIDOBOUMAN = "guidobouman"
    IVAN_ZHOU = "Ivan-Zhou"
    JJ27 = "JJ27"
    JTSIV1 = "JTSIV1"
    KEVINSTUMPF = "kevinstumpf"
    LILLY_LUO = "lilly-luo"
    MASONC08 = "masonc08"
    MAX_ROZEN_OSS_DB = "max-rozen-oss-db"
    MEDHA_THAYUMANAVAN = "medha-thayumanavan"
    MICHAELPOCKETT_DB = "michaelpockett-db"
    MICHAELP_DB = "michaelp-db"
    MOUSUMI_B = "mousumi-b"
    POOJABHAT0 = "poojabhat0"
    RCLAREY = "rclarey"
    ROHITA5L = "rohita5l"
    SERVICE_CORPENG_DB = "service-corpeng-db"
    SHARBELTAOUK = "sharbeltaouk"
    SUNISHSHETH2009 = "sunishsheth2009"
    TAHER_DATABRICKS = "taher-databricks"
    TT_LE = "tt-le"
    USER_1JOYBOY = "1joyboy"
    XI_DB = "xi-db"
    XSH310 = "xsh310"


def validate_test_owner(test_owner: TestOwner) -> None:
    if not isinstance(test_owner, TestOwner):
        raise ValueError("test_owner must be a TestOwner enum member")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "owner(test_owner): exactly one responsible TestOwner enum member"
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    errors = []
    for item in items:
        marks = list(item.iter_markers("owner"))
        if len(marks) != 1:
            errors.append(f"{item.nodeid}: expected exactly one owner marker, got {len(marks)}")
            continue
        mark = marks[0]
        if mark.args or set(mark.kwargs) != {"test_owner"}:
            errors.append(f"{item.nodeid}: use @pytest.mark.owner(test_owner=TestOwner.MEMBER)")
            continue
        try:
            validate_test_owner(mark.kwargs["test_owner"])
        except ValueError as error:
            errors.append(f"{item.nodeid}: {error}")
    if errors:
        raise pytest.UsageError("Invalid test ownership:\n" + "\n".join(errors))
