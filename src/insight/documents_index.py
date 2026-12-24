"""Per-tenant multilingual document search."""

import re
from dataclasses import dataclass
from importlib.resources import files

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from insight.config import Settings


class FastEmbeddings(Embeddings):
    """Local ONNX embeddings, so documents never leave the machine."""

    def __init__(self, model: str, cache_dir: str) -> None:
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model, cache_dir=cache_dir)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def build_embeddings(settings: Settings) -> Embeddings:
    return FastEmbeddings(settings.embedding_model, settings.model_cache_dir)


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    text: str


def split_sections(filename: str, markdown: str) -> list[Section]:
    """One chunk per '## ' heading, so each citation points at a readable section."""
    sections = []
    for part in re.split(r"^## ", markdown, flags=re.MULTILINE)[1:]:
        title, _, body = part.partition("\n")
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        sections.append(Section(f"{filename}#{slug}", title.strip(), body.strip()))
    return sections


class DocumentIndex:
    def __init__(self, directory: str, embeddings: Embeddings) -> None:
        self._directory = directory
        self._embeddings = embeddings

    def _store(self, tenant_id: int) -> Chroma:
        # One collection per tenant: a missing filter cannot leak another shop's documents.
        return Chroma(
            collection_name=f"documents-tenant-{int(tenant_id)}",
            persist_directory=self._directory,
            embedding_function=self._embeddings,
            collection_metadata={"hnsw:space": "cosine"},
        )

    def rebuild(self, tenant_ids: list[int]) -> int:
        total = 0
        for tenant_id in tenant_ids:
            self._store(tenant_id).delete_collection()
            folder = files("insight").joinpath("documents", str(tenant_id))
            sections = [
                s
                for f in sorted(folder.iterdir(), key=lambda f: f.name)
                if f.name.endswith(".md")
                for s in split_sections(f.name, f.read_text(encoding="utf-8"))
            ]
            if sections:
                self._store(tenant_id).add_documents(
                    [
                        Document(f"{s.title}\n{s.text}", metadata={"id": s.id, "title": s.title})
                        for s in sections
                    ],
                    ids=[s.id for s in sections],
                )
            total += len(sections)
        return total

    def search(self, tenant_id: int, question: str, k: int = 4) -> list[Section]:
        return [
            Section(d.metadata["id"], d.metadata["title"], d.page_content)
            for d in self._store(tenant_id).similarity_search(question, k=k)
        ]
