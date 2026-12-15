
import type { components } from "../../api/target/schema";

type ArchiveFile = components["schemas"]["ArchiveFile"];

type TreeNode = {
  folders: Map<string, TreeNode>;
  files: ArchiveFile[];
};

function createNode(): TreeNode {
  return {
    folders: new Map(),
    files: [],
  };
}

function getFolder(
  root: TreeNode,
  parts: string[],
): TreeNode {
  let current = root;

  for (const part of parts.filter(Boolean)) {
    if (!current.folders.has(part)) {
      current.folders.set(part, createNode());
    }

    current = current.folders.get(part)!;
  }

  return current;
}

function Branch({
  tree,
  selected,
  onSelect,
}: {
  tree: TreeNode;
  selected?: string;
  onSelect: (id: string) => void;
}) {
  return (
    <ul className="space-y-1 pl-3">
      {[...tree.folders]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([name, child]) => (
          <li key={name}>
            <details open>
              <summary className="cursor-pointer font-semibold">
                {name}/
              </summary>

              {child.folders.size === 0 &&
              child.files.length === 0 ? (
                <p className="pl-4 text-xs text-muted">
                  Пустой каталог
                </p>
              ) : (
                <Branch
                  tree={child}
                  selected={selected}
                  onSelect={onSelect}
                />
              )}
            </details>
          </li>
        ))}

      {[...tree.files]
        .sort((a, b) =>
          a.relativePath.localeCompare(b.relativePath),
        )
        .map((file) => (
          <li key={file.fileId}>
            <button
              type="button"
              title={file.relativePath}
              aria-label={`Открыть файл ${file.relativePath}`}
              aria-pressed={selected === file.fileId}
              className={`w-full break-all rounded px-2 py-1 text-left ${
                selected === file.fileId
                  ? "bg-sunk font-semibold text-accent"
                  : "hover:bg-sunk"
              }`}
              onClick={() => onSelect(file.fileId)}
            >
              {file.relativePath.split("/").pop()}
            </button>
          </li>
        ))}
    </ul>
  );
}

export function ArchiveTree({
  files,
  emptyDirectories = [],
  selected,
  onSelect,
  label,
}: {
  files: ArchiveFile[];
  emptyDirectories?: string[];
  selected?: string;
  onSelect: (id: string) => void;
  label: string;
}) {
  const root = createNode();

  for (const file of files) {
    const parts = file.relativePath.split("/");
    const folder = getFolder(root, parts.slice(0, -1));

    folder.files.push(file);
  }

  for (const path of emptyDirectories) {
    getFolder(root, path.split("/"));
  }

  return (
    <nav
      aria-label={label}
      className="max-h-64 overflow-auto border-b border-line p-3 text-sm"
    >
      <p className="mb-2 font-semibold">
        Файлы архива
      </p>

      <p className="mb-3 text-xs text-muted">
        Java-файлов: {files.length}
      </p>

      {files.length === 0 &&
      emptyDirectories.length === 0 ? (
        <p className="text-muted">
          Файлы отсутствуют.
        </p>
      ) : (
        <Branch
          tree={root}
          selected={selected}
          onSelect={onSelect}
        />
      )}
    </nav>
  );
}
