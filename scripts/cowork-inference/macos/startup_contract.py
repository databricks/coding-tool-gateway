STARTUP_RECORD_SCHEMA_VERSION = 2
LEGACY_STARTUP_RECORD_SCHEMA_VERSION = 1
MAX_STARTUP_ATTEMPTS = 6
LEGACY_MAX_STARTUP_ATTEMPTS = 2
STARTUP_JOURNEYS = frozenset({"inference-file", "skill-routing-on", "routing-off"})
STARTUP_RECORD_FIELDS = frozenset(
    {
        "schemaVersion",
        "journeyId",
        "firstStartupOutcome",
        "firstFailureReason",
        "finalStartupOutcome",
        "startupAttemptCount",
        "recovered",
        "complete",
    }
)
NATIVE_LOG_BASENAMES = (
    "native.log",
    *(f"native-attempt-{number}.log" for number in range(2, MAX_STARTUP_ATTEMPTS + 1)),
)


def unique_json_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate startup marker field")
        value[key] = item
    return value


def native_log_basename(attempt_number):
    if type(attempt_number) is not int or not 1 <= attempt_number <= MAX_STARTUP_ATTEMPTS:
        raise ValueError("Invalid native log attempt number")
    return NATIVE_LOG_BASENAMES[attempt_number - 1]


def valid_startup_record(record):
    if not isinstance(record, dict) or set(record) != STARTUP_RECORD_FIELDS:
        return False
    schema_version = record["schemaVersion"]
    if type(schema_version) is not int or schema_version not in {
        LEGACY_STARTUP_RECORD_SCHEMA_VERSION,
        STARTUP_RECORD_SCHEMA_VERSION,
    }:
        return False
    if not isinstance(record["journeyId"], str) or record["journeyId"] not in STARTUP_JOURNEYS:
        return False
    first = record["firstStartupOutcome"]
    final = record["finalStartupOutcome"]
    reason = record["firstFailureReason"]
    attempts = record["startupAttemptCount"]
    recovered = record["recovered"]
    maximum = (
        LEGACY_MAX_STARTUP_ATTEMPTS
        if schema_version == LEGACY_STARTUP_RECORD_SCHEMA_VERSION
        else MAX_STARTUP_ATTEMPTS
    )
    if type(attempts) is not int or not 1 <= attempts <= maximum:
        return False
    if first not in ("success", "failure", "unknown") or final not in (
        "success",
        "failure",
        "unknown",
    ):
        return False
    if reason not in (None, "native_vm_connection_timeout", "other"):
        return False
    if first == "success" and reason is not None:
        return False
    if first == "failure" and reason is None:
        return False
    if attempts == 1 and first != final:
        return False
    if attempts > 1 and (first != "failure" or reason != "native_vm_connection_timeout"):
        return False
    if type(recovered) is not bool or type(record["complete"]) is not bool:
        return False
    expected_recovery = (
        (attempts == 2 if schema_version == LEGACY_STARTUP_RECORD_SCHEMA_VERSION else attempts > 1)
        and first == "failure"
        and reason == "native_vm_connection_timeout"
        and final == "success"
    )
    if recovered != expected_recovery:
        return False
    return not record["complete"] or "unknown" not in (first, final)
