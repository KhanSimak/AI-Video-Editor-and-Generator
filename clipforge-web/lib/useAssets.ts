"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Asset } from "./api";

export function useAssets() {
  const [assets, setAssets] = useState<Asset[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const reload = useCallback(async () => {
    try { setAssets(await api<Asset[]>("GET", "/assets")); setError(""); }
    catch (e) { setError((e as Error).message); }
    setLoading(false);
  }, []);
  useEffect(() => { reload(); }, [reload]);
  const byKey = useMemo(() => Object.fromEntries(assets.map((a) => [a.storage_key, a])), [assets]);
  return { assets, byKey, error, loading, reload };
}
