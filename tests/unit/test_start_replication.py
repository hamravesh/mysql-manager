from unittest.mock import MagicMock

import pytest
from pymysql.err import OperationalError

from mysql_manager.exceptions import MysqlReplicationException
from mysql_manager.instance import Mysql


@pytest.fixture
def replica(monkeypatch):
    node = Mysql("local", "root", "", "s1", "replica")
    node.source = Mysql("remote", "root", "", "remote", "source")
    monkeypatch.setattr(node.source, "ping", lambda: True)
    monkeypatch.setattr(node, "find_config_problems", lambda: [])
    monkeypatch.setattr(node, "get_replica_status", MagicMock())
    monkeypatch.setattr(node, "_get_db", MagicMock())
    return node


def status(io="Yes", sql="Yes", host="remote", port=3306):
    return {
        "Replica_IO_Running": io,
        "Replica_SQL_Running": sql,
        "Source_Host": host,
        "Source_Port": port,
    }


@pytest.mark.parametrize("current", [
    status("Connecting", "Yes"),
    status("Yes", "No"),
    status("No", "Yes"),
    status("Connecting", "No"),
    status(host="donor-upstream"),
    status(port=3307),
    status("No", "No"),
    None,
])
def test_reconfigure_replication(replica, current):
    replica.get_replica_status.return_value = current
    execute = replica._get_db.return_value.cursor.return_value.__enter__.return_value.execute
    active = current is not None and (
        current["Replica_IO_Running"] != "No" or current["Replica_SQL_Running"] != "No"
    )
    statements = []

    def run(query):
        query = query.strip()
        if query.startswith("CHANGE REPLICATION SOURCE") and active and "STOP REPLICA" not in statements:
            raise OperationalError(3081, "Cannot change source with running replication threads")
        statements.append(query)

    execute.side_effect = run
    replica.start_replication("repl", "password")

    assert statements == (["STOP REPLICA"] if active else []) + [
        replica._generate_change_master_command("repl", "password").strip(),
        "SET PERSIST READ_ONLY=1",
        "START REPLICA",
    ]


def test_healthy_replication_is_untouched(replica):
    replica.get_replica_status.return_value = status()
    replica.start_replication("repl", "password")
    replica._get_db.assert_not_called()


def test_stop_failure_aborts_reconfiguration(replica):
    replica.get_replica_status.return_value = status("Connecting", "Yes")
    execute = replica._get_db.return_value.cursor.return_value.__enter__.return_value.execute
    execute.side_effect = OperationalError(3024, "stop timed out")
    with pytest.raises(MysqlReplicationException):
        replica.start_replication("repl", "password")
    execute.assert_called_once_with("STOP REPLICA")
