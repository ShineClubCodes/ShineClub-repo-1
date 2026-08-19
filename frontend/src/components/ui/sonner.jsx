import { Toaster as Sonner, toast } from "sonner"

const Toaster = ({
  ...props
}) => {
  return (
    <Sonner
      theme="dark"
      className="toaster group"
      toastOptions={{
        classNames: {
          toast:
            "group toast group-[.toaster]:bg-[#141821] group-[.toaster]:text-slate-100 group-[.toaster]:border group-[.toaster]:border-white/10 group-[.toaster]:rounded-xl group-[.toaster]:shadow-2xl group-[.toaster]:backdrop-blur-xl",
          description: "group-[.toast]:text-slate-400",
          actionButton:
            "group-[.toast]:bg-amber-400 group-[.toast]:text-amber-950 group-[.toast]:font-semibold",
          cancelButton:
            "group-[.toast]:bg-white/5 group-[.toast]:text-slate-300",
          success: "group-[.toaster]:text-emerald-300",
          error: "group-[.toaster]:text-red-300",
        },
      }}
      {...props} />
  );
}

export { Toaster, toast }
