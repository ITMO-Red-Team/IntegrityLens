import type { components } from "../../api/target/schema";

type File = components["schemas"]["ArchiveFile"];
type Node = { folders: Map<string, Node>; files: File[] };
const node = (): Node => ({ folders: new Map(), files: [] });

function folder(root: Node, parts: string[]) {
  let current = root;
  for (const part of parts.filter(Boolean)) {
    if (!current.folders.has(part)) current.folders.set(part, node());
    current = current.folders.get(part)!;
  }
  return current;
}

function Branch({ tree, selected, onSelect }: {
  tree: Node; selected?: string; onSelect: (id: string) => void;
}) {
  return (
    <ul className="space-y-1 pl-3">
      {[...tree.folders].sort(([a], [b]) => a.localeCompare(b)).map(([name, child]) => (
        <li key={name}>
          <details open>
            <summary className="cursor-pointer font-semibold">{name}/</summary>
            <Branch tree={child} selected={selected} onSelect={onSelect} />
          </details>
        </li>
      ))}
      {[...tree.files].sort((a, b) => a.relativePath.localeCompare(b.relativePath)).map(file => (
        <li key={file.fileId}>
          <button type="button" title={file.relativePath}
            aria-label={`Открыть файл ${file.relativePath}`}
            aria-pressed={selected === file.fileId}
            className={`w-full break-all rounded px-2 py-1 text-left ${selected === file.fileId ? "bg-sunk font-semibold text-accent" : "hover:bg-sunk"}`}
            onClick={() => onSelect(file.fileId)}>
            {file.relativePath.split("/").pop()}
          </button>
        </li>
      ))}
    </ul>
  );
}

export function ArchiveTree({ files, emptyDirectories = [], selected, onSelect, label }: {
  files: File[]; emptyDirectories?: string[]; selected?: string;
  onSelect: (id: string) => void; label: string;
}) {
  const root = node();
  for (const file of files) folder(root, file.relativePath.split("/").slice(0, -1)).files.push(file);
  for (const path of emptyDirectories) folder(root, path.split("/"));
  return (
    <nav aria-label={label} className="max-h-48 overflow-auto border-b border-line p-3 text-sm">
      <p className="mb-2 font-semibold">Файлы архива</p>
      <Branch tree={root} selected={selected} onSelect={onSelect} />
    </nav>
  );
}
