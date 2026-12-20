import { redirect } from "next/navigation";
import { AppSidebar } from "@/components/app-sidebar";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { getAllowance, getMe, listScans } from "@/lib/api/client";
import { sessionToken } from "@/lib/session";

/**
 * The signed-in shell: shadcn's dashboard-01 sidebar layout, fed real data.
 *
 * The sidebar's recent scans, allowance and account all come from the API
 * here, once per navigation, rather than each page fetching them again.
 */
export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const token = await sessionToken();
  if (!token) redirect("/signin");

  const [me, scans, allowance] = await Promise.all([
    getMe(token),
    listScans(token),
    getAllowance(token),
  ]);

  if (!me.ok && me.error.kind === "unauthorized") redirect("/signin");

  return (
    <SidebarProvider
      style={
        {
          "--sidebar-width": "calc(var(--spacing) * 64)",
          "--header-height": "calc(var(--spacing) * 12)",
        } as React.CSSProperties
      }
    >
      <AppSidebar
        variant="inset"
        user={me.ok ? me.value : null}
        recent={scans.ok ? scans.value.slice(0, 6) : []}
        allowance={allowance.ok ? allowance.value : null}
      />
      <SidebarInset>{children}</SidebarInset>
    </SidebarProvider>
  );
}
