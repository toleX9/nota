// src/hooks/useDocuments.ts
// Single source of truth for the document list.
// Use this hook in Dashboard, Documents, Upload — wherever you need the list.
import { useState, useEffect, useCallback } from "react";
import { listDocuments, deleteDocument, DocumentOut } from "@/api/documents";

export function useDocuments() {
  const [documents,  setDocuments]  = useState<DocumentOut[]>([]);
  const [isLoading,  setIsLoading]  = useState(true);
  const [error,      setError]      = useState<Error | null>(null);

  const fetch = useCallback(async () => {
    setIsLoading(true);
    try {
      const docs = await listDocuments();
      setDocuments(docs);
      setError(null);
    } catch (e) {
      setError(e as Error);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => { fetch(); }, [fetch]);

  const deleteDoc = useCallback(async (id: string) => {
    await deleteDocument(id);
    // Optimistic: remove immediately, then re-fetch to sync with server
    setDocuments(prev => prev.filter(d => d.id !== id));
    await fetch();
  }, [fetch]);

  return { documents, isLoading, error, refetch: fetch, deleteDoc };
}
