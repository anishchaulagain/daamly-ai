"use client";

import { GaugeIcon, LayoutDashboardIcon, PlusIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type * as React from "react";
import { NavUser } from "@/components/nav-user";
import { ScanStatus } from "@/components/scan-status";
import { Progress } from "@/components/ui/progress";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";
import type { Allowance, Me, ScanSummary } from "@/lib/api/client";
import { npr } from "@/lib/format";

/**
 * Brand, the main action, navigation, recent scans, and the account at the
 * foot. The structure is from shadcn/ui's dashboard-01 block (MIT).
 */
export function AppSidebar({
  user,
  recent,
  allowance,
  ...props
}: React.ComponentProps<typeof Sidebar> & {
  user: Me | null;
  recent: ScanSummary[];
  allowance: Allowance | null;
}) {
  const path = usePathname();

  return (
    <Sidebar collapsible="offcanvas" {...props}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild className="data-[slot=sidebar-menu-button]:p-1.5!">
              <Link href="/">
                {/* द, the first letter of दाम (price), where a template puts its logo. */}
                <span className="flex size-7 items-center justify-center rounded-md bg-primary pt-0.5 text-base font-semibold text-primary-foreground">
                  द
                </span>
                <span className="text-lg font-semibold tracking-tight">Daamly</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>

      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent className="flex flex-col gap-2">
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  asChild
                  tooltip="New scan"
                  className="bg-primary text-primary-foreground duration-200 ease-linear hover:bg-primary/90 hover:text-primary-foreground active:bg-primary/90 active:text-primary-foreground"
                >
                  <Link href="/scan/new">
                    <PlusIcon />
                    <span>New scan</span>
                  </Link>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton asChild tooltip="Overview" isActive={path === "/"}>
                  <Link href="/">
                    <LayoutDashboardIcon />
                    <span>Overview</span>
                  </Link>
                </SidebarMenuButton>
              </SidebarMenuItem>
              <SidebarMenuItem>
                <SidebarMenuButton asChild tooltip="Usage" isActive={path === "/usage"}>
                  <Link href="/usage">
                    <GaugeIcon />
                    <span>Usage</span>
                  </Link>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>

        {recent.length > 0 && (
          <SidebarGroup className="group-data-[collapsible=icon]:hidden">
            <SidebarGroupLabel>Recent scans</SidebarGroupLabel>
            <SidebarMenu>
              {recent.map((scan) => (
                <SidebarMenuItem key={scan.id}>
                  <SidebarMenuButton asChild isActive={path === `/scan/${scan.id}`}>
                    <Link href={`/scan/${scan.id}`}>
                      <ScanStatus status={scan.status} dotOnly />
                      <span className="truncate">{scan.product}</span>
                    </Link>
                  </SidebarMenuButton>
                  {/* Repeat scans of one product share a name; the price
                      they found is what tells them apart at a glance. */}
                  {scan.summary.lowNpr !== null && (
                    <SidebarMenuBadge className="figures text-muted-foreground">
                      {npr(scan.summary.lowNpr).replace("रु ", "")}
                    </SidebarMenuBadge>
                  )}
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroup>
        )}
      </SidebarContent>

      <SidebarFooter>
        {allowance && (
          <div
            className="px-2 pb-1 group-data-[collapsible=icon]:hidden"
            title="Model requests reset at midnight UTC. Scanning the same photo twice costs nothing."
          >
            <div className="flex items-baseline justify-between text-xs">
              <span className="font-medium">Model requests today</span>
              <span className="figures text-muted-foreground">
                {allowance.spent} of {allowance.limit}
              </span>
            </div>
            <Progress value={(allowance.spent / allowance.limit) * 100} aria-label="Model requests used today" className="mt-2 h-1.5 bg-sidebar-accent" />
            <p className="mt-2 text-xs text-muted-foreground">
              Enough for about {Math.floor(allowance.remaining / 2)} more scans
            </p>
          </div>
        )}
        {user && <NavUser user={user} />}
      </SidebarFooter>
    </Sidebar>
  );
}
