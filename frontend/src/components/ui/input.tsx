import { forwardRef, type InputHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input
      ref={ref}
      className={cn("h-12 w-full rounded-xl bg-bubble px-4 text-base", className)}
      {...props}
    />
  ),
);
Input.displayName = "Input";
