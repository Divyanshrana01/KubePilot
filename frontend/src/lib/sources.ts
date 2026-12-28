// The indexed files are named after their page on kubernetes.io, for example
// concepts__workloads__pods.html is kubernetes.io/docs/concepts/workloads/pods/

const KUBERNETES_NAMES: Record<string, string> = {
  statefulset: "StatefulSet",
  daemonset: "DaemonSet",
  configmap: "ConfigMap",
  rbac: "RBAC",
  pss: "PSS",
  cpu: "CPU",
  ui: "UI",
};

const isFile = (s: string) => /__.+\.\w+$/.test(s);
const isWeb = (s: string) => /^(https?:\/\/)?[\w-]+(\.[\w-]+)+(\/\S*)?$/.test(s) && !isFile(s);
const host = (s: string) => s.replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0];

// A short name to read, and the page to open when there is one.
export function describeSource(source: string): { name: string; url?: string } {
  if (isFile(source)) {
    const path = source.replace(/\.\w+$/, "").split("__");
    const words = path[path.length - 1].replace(/-v\d+$/, "").split("-");
    const name = words.map((w) => KUBERNETES_NAMES[w] ?? w).join(" ");
    return {
      name: name[0].toUpperCase() + name.slice(1),
      url: `https://kubernetes.io/docs/${path.join("/")}/`,
    };
  }
  if (/^https?:\/\//.test(source)) return { name: host(source), url: source };
  return { name: source };
}

// The answer may cite a web page by its domain only.
export function findSource(cited: string, sources: string[]): string | undefined {
  return sources.find((s) => s === cited) ?? sources.find((s) => isWeb(cited) && host(s) === host(cited));
}

export const CITE_PREFIX = "#source:";

// Turns "[concepts__workloads__pods.html]" and "[source: a.com, b.com]" into links that the
// answer renders as buttons. Code blocks are left alone, because YAML uses brackets too.
export function linkCitations(text: string, streaming: boolean): string {
  return text
    .split(/(```[\s\S]*?(?:```|$))/)
    .map((part, i) => {
      if (i % 2) return part;
      const linked = part.replace(
        /\s*\[(sources?:\s*)?([^[\]\n]+)\](?!\()/gi,
        (match, prefix: string | undefined, inner: string) => {
          if (/^database query$/i.test(inner)) return "";
          const items = inner.split(/[,;]\s*/);
          if (!items.every((s) => isFile(s) || (isWeb(s) && (prefix || s.startsWith("http"))))) return match;
          return items
            .map((s) => ` [${describeSource(s).name}](${CITE_PREFIX}${encodeURIComponent(s)})`)
            .join("");
        },
      );
      // a citation that is still being written would flash its raw file name
      return streaming ? linked.replace(/\s*\[[^\]\n]*$/, "") : linked;
    })
    .join("");
}
