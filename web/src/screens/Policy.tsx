import { useEffect, useState } from "react"
import { Copy } from "lucide-react"
import { toast } from "sonner"
import { api, type Policy } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { PageHeader, Panel, StatusPill } from "@/components/bits"
import { PolicyText, ruleIds } from "@/components/PolicyText"

export default function PolicyScreen() {
  const [policy, setPolicy] = useState<Policy | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    api.policy().then(setPolicy, (e: Error) => setErr(e.message))
  }, [])
  const rules = policy ? ruleIds(policy.text) : []

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <PageHeader
        title="Policy"
        meta={policy ? <>Cedar pay policy at <span className="id">{policy.path}</span>. Every payment is decided by this file; its hash is written into each trace.</> : "Cedar pay policy"}
      />
      {err && <p className="text-sm text-destructive">Could not read the policy: {err}</p>}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
        <div className="grid content-start gap-4">
          <Panel title="Fingerprint">
            {policy ? (
              <div className="space-y-2 text-[12.5px]">
                <div className="text-muted-foreground">SHA-256</div>
                <div className="id break-all">{policy.policy_hash}</div>
                <Button variant="outline" size="xs" onClick={() => void navigator.clipboard?.writeText(policy.policy_hash).then(() => toast.success("Hash copied"))}>
                  <Copy />Copy hash
                </Button>
              </div>
            ) : <Skeleton className="h-20" />}
          </Panel>
          <Panel title="Rules" bodyClassName="p-0" aside={<span className="num">{rules.length}</span>}>
            <ul className="divide-y">
              {rules.map((r) => (
                <li key={r.id}>
                  <a href={`#policy`} onClick={(e) => { e.preventDefault(); document.getElementById(`rule-${r.id}`)?.scrollIntoView({ block: "center", behavior: "smooth" }) }} className="flex items-center justify-between gap-2 px-4 py-2 text-[12.5px] hover:bg-muted/60">
                    <span className="id truncate">{r.id}</span>
                    {r.effect && <StatusPill tone={r.effect === "forbid" ? "blocked" : "done"}>{r.effect}</StatusPill>}
                  </a>
                </li>
              ))}
            </ul>
          </Panel>
        </div>
        <Panel bodyClassName="p-0" title="Policy text">
          {policy ? <div className="overflow-x-auto py-3 pr-4"><PolicyText text={policy.text} fired={new Set()} /></div> : <Skeleton className="m-4 h-96" />}
        </Panel>
      </div>
    </div>
  )
}
