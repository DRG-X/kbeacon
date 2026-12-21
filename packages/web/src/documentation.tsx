import type { components } from "./generated/api.js";

export function Documentation({
  reference,
}: {
  reference: components["schemas"]["Reference"];
}) {
  if (!reference.url.startsWith("https://docs.ros.org/en/")) return null;
  return (
    <details>
      <summary>ROS documentation · {reference.title}</summary>
      <p>{reference.excerpt}</p>
      <p>
        <a href={reference.url} target="_blank" rel="noopener noreferrer">
          {reference.url}
        </a>
      </p>
      <small>{reference.attribution}</small>
    </details>
  );
}
