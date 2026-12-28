import { cva, type VariantProps } from "class-variance-authority";
import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap font-semibold transition duration-150 active:scale-[0.97] disabled:pointer-events-none",
  {
    variants: {
      variant: {
        default: "bg-marker text-marker-foreground hover:brightness-95 disabled:opacity-40",
        ghost: "hover:bg-[color-mix(in_srgb,currentColor_12%,transparent)] disabled:opacity-40",
      },
      size: {
        default: "h-12 rounded-xl px-5",
        sm: "h-9 rounded-lg px-3 text-sm",
        icon: "h-12 w-12 rounded-xl",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => (
    <button ref={ref} className={cn(buttonVariants({ variant, size }), className)} {...props} />
  ),
);
Button.displayName = "Button";
