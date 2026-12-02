import os
import argparse
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import check_policy_updates as m

KST = ZoneInfo("Asia/Seoul")


def run(store, source):
    central = source == "central_welfare"
    key = (
        os.getenv("CENTRAL_WELFARE_API_KEY")
        if central else os.getenv("DATA_GO_KR_API_KEY")
    )

    if not key:
        raise m.CheckError("Missing API key")

    budget = int(os.getenv(
        "CENTRAL_DAILY_BUDGET" if central
        else "LOCAL_DAILY_BUDGET",
        "80" if central else "800"
    ))

    today = datetime.now(KST).date().isoformat()
    month = today[:7]

    progress_path = store / f"{source}-progress.json"
    state = m.read(store / "state.json")

    progress = (
        m.read(progress_path)
        if progress_path.exists() else None
    )

    def save(message):
        m.write(progress_path, progress)
        m.git_save(store, message)

    send = lambda data: m.submit(
        data,
        os.getenv("POLICY_UPDATE_API_URL", ""),
        os.getenv("POLICY_UPDATE_API_TOKEN", "")
    )

    pending = m.read(store / "pending.json")

    if pending:
        m.finish(store, state, pending, send, m.git_save)

    if progress and progress.get("status") == "complete":
        if progress["cycle"] == month:
            print(source, "Already completed")
            return
        progress = None

    if not progress:
        progress = {
            "cycle": month,
            "status": "collecting",
            "day": "",
            "rows": {},
            "details": {},
            "list_complete": False
        }

    run_id = f"monthly-{progress['cycle']}-{source}"

    if (store / "runs" / f"{run_id}.json").exists():
        report = m.read(store / "runs" / f"{run_id}.json")

        if report["payload"]["status"] != "success":
            raise m.CheckError("Previous cycle requires review")

        progress["status"] = "complete"
        save(f"Complete {source}")
        return

    if progress["day"] == today:
        print(source, "Daily budget already reserved")
        return

    # Reserve daily budget before making network requests.
    progress["day"] = today
    save(f"Reserve daily budget {source} {today}")


    def report_failure(error):
        from uuid import uuid4

        failure_id = (
            f"failed-{source}-{today}-{uuid4().hex}"
        )

        data = m.payload(
            source,
            failure_id,
            m.now(),
            "failed",
            {},
            [],
            str(error)[:10000]
        )

        current_state = m.read(store / "state.json")

        if m.read(store / "pending.json"):
            raise m.CheckError(
                "Unresolved pending request"
            )

        pending_failure = {
            "payload": data,
            "candidate": None
        }

        m.write(
            store / "pending.json",
            pending_failure
        )

        m.git_save(
            store,
            f"Journal failure {failure_id}"
        )

        m.finish(
            store,
            current_state,
            pending_failure,
            send,
            m.git_save
        )

    used = 0

    def fetch(url, key, params):
        nonlocal used

        if used >= budget:
            raise m.CheckError("Daily budget exhausted")

        used += 1
        return m.fetch_page(url, key, params)

    url = m.CENTRAL if central else m.LOCAL

    detail_url = (
        m.CENTRAL.replace(
            "NationalWelfarelistV001",
            "NationalWelfaredetailedV001"
        )
        if central else
        m.LOCAL.replace(
            "LcgvWelfarelist",
            "LcgvWelfaredetailed"
        )
    )

    try:
        if not progress["list_complete"]:
            rows = {}

            for region in ([None] if central else m.REGIONS):
                batch = m.collect(
                    url,
                    key,
                    {} if central else {"ctpvNm": region},
                    fetch=fetch
                )

                if rows.keys() & batch.keys():
                    raise m.CheckError("Duplicate regional ID")

                rows.update(batch)

            progress["rows"] = rows
            progress["list_complete"] = True
            save(f"List collected {source}")

        for sid, row in progress["rows"].items():
            if sid in progress["details"]:
                continue

            if used >= budget:
                break

            used += 1

            detail = m.detail(detail_url, key, sid)

            progress["details"][sid] = m.canonical(
                {**row, **detail}, source
            )

            if len(progress["details"]) % 25 == 0:
                save(f"Checkpoint {source}")

            m.time.sleep(0.4)

    except m.CheckError as error:
        save(f"Interrupted collection {source}")

        if str(error) != "Daily budget exhausted":
            report_failure(error)

        raise

    save(f"Daily collection {source}")

    total = len(progress["rows"])
    collected = len(progress["details"])

    print(source, collected, "/", total)
    print("API calls today:", used)

    if not total or collected != total:
        print("Incomplete: snapshot unchanged")
        return

    # Recheck the complete list before publishing changes.
    verified = {}

    try:
        for region in ([None] if central else m.REGIONS):
            batch = m.collect(
                url, key,
                {} if central else {"ctpvNm": region},
                fetch=fetch
            )

            if verified.keys() & batch.keys():
                raise m.CheckError("Duplicate regional ID")

            verified.update(batch)

    except m.CheckError as error:
        save(f"Final verification deferred {source}")

        if str(error) != "Daily budget exhausted":
            report_failure(error)

        raise

    def comparable_list(rows):
        return {
            sid: {
                k: v for k, v in row.items()
                if k not in {"inqNum", "detail_inqNum"}
            }
            for sid, row in rows.items()
        }

    if m.digest(comparable_list(verified)) != m.digest(
        comparable_list(progress["rows"])
    ):
        progress["rows"] = verified
        progress["details"] = {}
        progress["list_complete"] = True
        save(f"Restart changed collection {source}")
        print("List changed during collection; snapshot unchanged")
        return

    status = m.process(
        store,
        source,
        run_id,
        lambda: progress["details"],
        send,
        save=m.git_save
    )

    if status != "success":
        raise m.CheckError("Collection requires review")

    progress["status"] = "complete"
    save(f"Complete {source}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument(
        "--source",
        choices=["central_welfare", "local_welfare"],
        required=True
    )
    args = parser.parse_args()
    run(args.store, args.source)
