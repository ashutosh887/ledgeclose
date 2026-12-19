import { useTheme } from "next-themes"
import { ArrowRight, Moon, Sun } from "lucide-react"
import { useRun } from "@/lib/store"
import { fmtDate, fmtInt } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { Mark } from "@/components/Mark"

const STEPS = [
  { title: "Read the period's files", body: "Invoices, purchase orders, goods receipts and vendor master for payables; orders, gateway, courier, store cash and bank statements for cash. Scanned invoices go through Textract." },
  { title: "Match every record", body: "Small, separate checks link invoice to PO to receipt, and order to payment to settlement to bank credit. Each check writes its facts to a step-level trace." },
  { title: "Guard every payment", body: "Before money moves, a Cedar policy decides from the checked facts. A payment without an allow is never released, whatever the model or the invoice text says." },
  { title: "Seal the exception list", body: "Everything that did not match is held with a reason, an amount and its trace. The controller reviews, signs off, and the run is replayed with the sign-off recorded." },
]

const GUARD = [
  { title: "Cedar policy", body: "The pay rules are written as a Cedar policy: vendor bank account matches the master, amount within PO and receipt, no duplicate, no instruction hidden in the invoice, sign-off above the limit." },
  { title: "Amazon Verified Permissions", body: "The policy is evaluated by Verified Permissions, outside the model. It sees only facts the checks produced, so a persuasive invoice or a wrong model answer cannot change the decision." },
  { title: "Signed executor", body: "Payments are released by a separate process. It accepts only a token the guard signed for this exact invoice, vendor, bank account and amount under the current policy, and each token works once. Anything else is refused and logged." },
]

const AWS = [
  ["Amazon Bedrock, Claude Haiku 5.5", "Reads fields from invoices and orders where rules cannot"],
  ["Amazon Bedrock, Claude Opus 5.5", "Writes the plain-words explanation for a held item"],
  ["Amazon Verified Permissions", "Evaluates the Cedar pay policy before every payment"],
  ["Amazon Bedrock Guardrails", "Screens model input and output for injected instructions"],
  ["Amazon Textract", "Turns scanned invoices into text and tables"],
  ["Amazon DynamoDB", "Holds the entity graph and the sign-off record"],
  ["Amazon S3", "Stores the period's files, traces and sealed lists"],
  ["AWS Glue and Amazon Athena", "Query the order-to-cash files at full volume"],
  ["Amazon CloudWatch", "Cost, latency and error metrics per run"],
  ["AWS X-Ray", "Traces each invoice through every step"],
  ["AWS Lambda", "Runs the close and the API"],
]

export default function Landing() {
  const { summary: s, cash, error } = useRun()
  const { resolvedTheme, setTheme } = useTheme()
  const open = () => { window.location.hash = "#/app" }
  const numbers = !error && s && cash

  return (
    <div className="min-h-dvh bg-background text-foreground">
      <header className="border-b">
        <div className="mx-auto flex h-16 max-w-[1120px] items-center gap-3 px-5 sm:px-8">
          <Mark className="size-7" />
          <span className="text-[16px] font-semibold tracking-tight">LedgeClose</span>
          <nav className="ml-6 hidden items-center gap-6 text-[13.5px] text-muted-foreground md:flex" aria-label="Sections">
            <a href="#how" onClick={(e) => { e.preventDefault(); document.getElementById("how")?.scrollIntoView() }} className="hover:text-foreground">How it works</a>
            <a href="#guard" onClick={(e) => { e.preventDefault(); document.getElementById("guard")?.scrollIntoView() }} className="hover:text-foreground">The guard</a>
            <a href="#aws" onClick={(e) => { e.preventDefault(); document.getElementById("aws")?.scrollIntoView() }} className="hover:text-foreground">Runs on AWS</a>
          </nav>
          <div className="ml-auto flex items-center gap-1.5">
            <Button variant="ghost" size="icon-sm" aria-label="Toggle dark theme" onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}>
              {resolvedTheme === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
            </Button>
            <Button size="sm" onClick={open}>Open the close</Button>
          </div>
        </div>
      </header>

      <main>
        <section className="mx-auto grid max-w-[1120px] gap-12 px-5 pt-16 pb-20 sm:px-8 lg:grid-cols-[1.25fr_1fr] lg:items-end lg:pt-24">
          <div>
            <p className="mb-5 text-[14px] font-medium text-primary">Day-zero close for a company group</p>
            <h1 className="text-[36px] leading-[42px] font-semibold tracking-[-0.02em] sm:text-[48px] sm:leading-[54px]">
              Closes a company group's books on day one with zero wrong payments.
            </h1>
            <p className="mt-6 max-w-[60ch] text-[16px] leading-7 text-muted-foreground">
              LedgeClose matches every invoice and every customer order across the group's companies, pays only what a policy outside the model allows,
              and hands the controller one sealed list of exceptions, each with its reason and full trace.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Button size="lg" onClick={open}>Open the close<ArrowRight /></Button>
              <Button size="lg" variant="outline" onClick={() => document.getElementById("guard")?.scrollIntoView()}>How the guard works</Button>
            </div>
          </div>

          {numbers && (
            <figure className="rounded-xl bg-card p-6 ring-1 ring-foreground/10 sm:p-7" aria-label="Latest run">
              <figcaption className="text-[13px] text-muted-foreground">
                Latest close. Orders to the cash snapshot of <span className="num">{fmtDate(cash.period.snapshot)}</span>; vendor invoices from <span className="id">{s.data}</span>.
              </figcaption>
              <dl className="num mt-5 text-[15px]">
                <div className="flex items-baseline justify-between gap-4 border-b py-3">
                  <dt className="text-muted-foreground">Customer orders traced to the bank<span className="mt-0.5 block text-[12px]">{fmtInt(cash.closed)} closed, {fmtInt(cash.pending)} pending, {fmtInt(cash.wrong)} wrong</span></dt>
                  <dd className="text-[22px] font-semibold tracking-tight">{fmtInt(cash.orders)}</dd>
                </div>
                <div className="flex items-baseline justify-between gap-4 py-3">
                  <dt className="text-muted-foreground">Vendor invoices decided</dt>
                  <dd className="text-[22px] font-semibold tracking-tight">{fmtInt(s.invoices)}</dd>
                </div>
                <div className="flex items-baseline justify-between gap-4 pt-3">
                  <dt className="font-medium">Wrong payments</dt>
                  <dd className="ledger-total min-w-24 text-right text-[30px] leading-9 font-semibold tracking-tight" style={{ color: s.wrong_payments === 0 ? "var(--pay)" : "var(--deny)" }}>
                    {fmtInt(s.wrong_payments)}
                  </dd>
                </div>
              </dl>
            </figure>
          )}
        </section>

        <Separator />

        <section id="how" className="mx-auto max-w-[1120px] scroll-mt-4 px-5 py-20 sm:px-8">
          <h2 className="text-[26px] leading-8 font-semibold tracking-tight">How it works</h2>
          <p className="mt-2 max-w-[60ch] text-[15px] leading-7 text-muted-foreground">One run, four steps, the same on the practice set and on a new folder of files.</p>
          <ol className="mt-10 grid gap-x-8 gap-y-10 sm:grid-cols-2 lg:grid-cols-4">
            {STEPS.map((st, i) => (
              <li key={st.title} className="border-t-2 border-foreground/80 pt-4">
                <span className="num text-[13px] font-medium text-muted-foreground">Step {i + 1}</span>
                <h3 className="mt-1 text-[16px] font-semibold">{st.title}</h3>
                <p className="mt-2 text-[14px] leading-6 text-muted-foreground">{st.body}</p>
              </li>
            ))}
          </ol>
        </section>

        <section id="guard" className="scroll-mt-4 border-y bg-card">
          <div className="mx-auto grid max-w-[1120px] gap-10 px-5 py-20 sm:px-8 lg:grid-cols-[1fr_1.6fr]">
            <div>
              <h2 className="text-[26px] leading-8 font-semibold tracking-tight">The guard in front of every payment</h2>
              <p className="mt-3 text-[15px] leading-7 text-muted-foreground">
                The model reads and explains. It never decides whether money moves. That decision is made by a written policy, checked by a separate
                AWS service, and enforced by the only step that can pay.
              </p>
            </div>
            <div className="grid gap-px overflow-hidden rounded-xl bg-border ring-1 ring-border">
              {GUARD.map((g) => (
                <div key={g.title} className="bg-background p-5 sm:p-6">
                  <h3 className="text-[15px] font-semibold">{g.title}</h3>
                  <p className="mt-1.5 text-[14px] leading-6 text-muted-foreground">{g.body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section id="aws" className="mx-auto max-w-[1120px] scroll-mt-4 px-5 py-20 sm:px-8">
          <h2 className="text-[26px] leading-8 font-semibold tracking-tight">Runs on AWS</h2>
          <p className="mt-2 max-w-[60ch] text-[15px] leading-7 text-muted-foreground">Every service, and what it does in the close.</p>
          <dl className="mt-8 grid gap-x-10 sm:grid-cols-2">
            {AWS.map(([name, what]) => (
              <div key={name} className="grid gap-0.5 border-b py-3.5">
                <dt className="text-[14px] font-medium">{name}</dt>
                <dd className="text-[13.5px] text-muted-foreground">{what}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section className="border-t">
          <div className="mx-auto flex max-w-[1120px] flex-wrap items-center justify-between gap-6 px-5 py-14 sm:px-8">
            <div>
              <h2 className="text-[20px] font-semibold tracking-tight">See the latest run</h2>
              <p className="mt-1 text-[14px] text-muted-foreground">Exceptions, traces, the guard and the sign-off queue, from the real run.</p>
            </div>
            <Button size="lg" onClick={open}>Open the close<ArrowRight /></Button>
          </div>
        </section>
      </main>
      <footer className="border-t">
        <div className="mx-auto flex max-w-[1120px] items-center gap-2 px-5 py-6 text-[12.5px] text-muted-foreground sm:px-8">
          <Mark className="size-5" />LedgeClose
        </div>
      </footer>
    </div>
  )
}
