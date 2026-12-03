"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import HealthBadge from "./HealthBadge";

const NAV = [["How to use", "/guide"], ["Create", "/create"], ["Editor", "/editor"], ["Library", "/library"]] as const;

export default function TopNav() {
  const path = usePathname();
  return (
    <header className="topbar">
      <Link href="/" className="brand"><span className="brand-mark" aria-hidden />ClipForge</Link>
      <nav className="nav" aria-label="Main">
        {NAV.map(([label, href]) => <Link key={href} href={href} aria-current={path === href ? "page" : undefined}>{label}</Link>)}
      </nav>
      <div className="top-right"><HealthBadge /></div>
    </header>
  );
}
