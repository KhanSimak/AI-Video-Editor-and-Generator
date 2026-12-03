import type { ButtonHTMLAttributes, ReactNode } from "react";

type Variant = "default" | "primary" | "ghost" | "danger";
export function Button({ variant = "default", size, className = "", type = "button", ...p }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "lg" }) {
  const v = variant === "default" ? "" : variant;
  return <button type={type} {...p} className={`btn ${v} ${size ?? ""} ${className}`.replace(/\s+/g, " ").trim()} />;
}
export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}</label>;
}
export function ErrorNote({ children }: { children?: ReactNode }) {
  return children ? <p role="alert" className="alert">{children}</p> : null;
}
