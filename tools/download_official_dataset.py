from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from harbor.models.task.id import PackageTaskId
from harbor.registry.client.package import PackageDatasetClient
from harbor.tasks.client import TaskClient


async def download_dataset(
    dataset_spec: str,
    output_dir: Path,
    concurrency: int,
) -> None:
    client = PackageDatasetClient()
    metadata = await client.get_dataset_metadata(dataset_spec)

    package_ids = [
        task_id
        for task_id in metadata.task_ids
        if isinstance(task_id, PackageTaskId)
    ]
    if len(package_ids) != len(metadata.task_ids):
        raise RuntimeError("Published dataset contains non-package task IDs")

    output_dir.mkdir(parents=True, exist_ok=True)
    completed = 0

    def on_complete(task_id: PackageTaskId, _result: object) -> None:
        nonlocal completed
        completed += 1
        print(
            f"[{completed:02d}/{len(package_ids):02d}] "
            f"{task_id.org}/{task_id.name}@{task_id.ref}",
            flush=True,
        )

    task_client = TaskClient()
    await task_client._download_package_tasks(
        package_ids,
        output_dir=output_dir,
        export=True,
        max_concurrency=concurrency,
        on_task_download_complete=on_complete,
    )
    await client.download_dataset_files(metadata, output_dir=output_dir)

    manifest = {
        "dataset": metadata.name,
        "dataset_ref": metadata.version,
        "description": metadata.description,
        "task_count": len(package_ids),
        "tasks": [
            {
                "org": task_id.org,
                "name": task_id.name,
                "ref": task_id.ref,
            }
            for task_id in package_ids
        ],
        "dataset_files": [
            {
                "path": file_info.path,
                "content_hash": file_info.content_hash,
                "storage_path": file_info.storage_path,
            }
            for file_info in metadata.files
        ],
    }
    (output_dir / "registry-resolution.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Download a Harbor package dataset with bounded concurrency. "
            "This preserves Harbor's official resolver and archive verifier "
            "while avoiding overloaded HTTP/2 proxy connections."
        )
    )
    parser.add_argument("dataset_spec")
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()

    if args.concurrency < 1:
        parser.error("--concurrency must be at least 1")

    asyncio.run(
        download_dataset(
            dataset_spec=args.dataset_spec,
            output_dir=args.output_dir.resolve(),
            concurrency=args.concurrency,
        )
    )


if __name__ == "__main__":
    main()

