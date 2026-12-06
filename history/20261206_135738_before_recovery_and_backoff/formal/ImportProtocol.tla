---------------------------- MODULE ImportProtocol ----------------------------
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS Tokens, Requests, Rows, AtomicCommit, ConsumeOnce, CheckExpiry,
          CheckPermit, BindChoices
None == "none"
Unknown == "unknown"
VARIABLES issued, live, expired, receipts, writes, visible, phase, ticket,
          permit, sameChoices, active, pending, badPermit, badExpiry, badReplay
vars == <<issued, live, expired, receipts, writes, visible, phase, ticket,
          permit, sameChoices, active, pending, badPermit, badExpiry, badReplay>>

Init == /\ issued = {} /\ live = {} /\ expired = {} /\ receipts = {}
        /\ writes = [t \in Tokens |-> 0] /\ visible = {}
        /\ phase = [r \in Requests |-> "idle"]
        /\ ticket = [r \in Requests |-> Unknown]
        /\ permit = [r \in Requests |-> FALSE]
        /\ sameChoices = [r \in Requests |-> TRUE]
        /\ active = None /\ pending = {}
        /\ badPermit = FALSE /\ badExpiry = FALSE /\ badReplay = FALSE

Issue(t) == /\ t \notin issued
            /\ issued' = issued \cup {t} /\ live' = live \cup {t}
            /\ UNCHANGED <<expired, receipts, writes, visible, phase, ticket,
                 permit, sameChoices, active, pending, badPermit, badExpiry, badReplay>>
Expire(t) == /\ t \in live /\ t \notin expired
             /\ expired' = expired \cup {t}
             /\ UNCHANGED <<issued, live, receipts, writes, visible, phase, ticket,
                  permit, sameChoices, active, pending, badPermit, badExpiry, badReplay>>
Evict(t) == /\ t \in live /\ live' = live \ {t}
            /\ UNCHANGED <<issued, expired, receipts, writes, visible, phase, ticket,
                 permit, sameChoices, active, pending, badPermit, badExpiry, badReplay>>

Submit(r,t,p,c) == /\ phase[r] = "idle"
                  /\ phase' = [phase EXCEPT ![r] = "waiting"]
                  /\ ticket' = [ticket EXCEPT ![r] = t]
                  /\ permit' = [permit EXCEPT ![r] = p]
                  /\ sameChoices' = [sameChoices EXCEPT ![r] = c]
                  /\ UNCHANGED <<issued, live, expired, receipts, writes, visible,
                       active, pending, badPermit, badExpiry, badReplay>>

Start(r) == LET t == ticket[r] IN
    /\ phase[r] = "waiting" /\ active = None
    /\ t \in live /\ t \in issued
    /\ (~CheckPermit \/ permit[r]) /\ (~CheckExpiry \/ t \notin expired)
    /\ (~ConsumeOnce \/ t \notin receipts) /\ writes[t] < 2
    /\ phase' = [phase EXCEPT ![r] = "writing"] /\ active' = r /\ pending' = {}
    /\ badPermit' = (badPermit \/ ~permit[r])
    /\ badExpiry' = (badExpiry \/ t \in expired)
    /\ UNCHANGED <<issued, live, expired, receipts, writes, visible, ticket,
         permit, sameChoices, badReplay>>

WriteRow(r,i) == /\ active = r /\ phase[r] = "writing" /\ i \notin pending
                 /\ pending' = pending \cup {i}
                 /\ visible' = IF AtomicCommit THEN visible
                               ELSE visible \cup {<<ticket[r],i>>}
                 /\ UNCHANGED <<issued, live, expired, receipts, writes, phase,
                      ticket, permit, sameChoices, active, badPermit, badExpiry, badReplay>>
Commit(r) == LET t == ticket[r] IN
    /\ active = r /\ phase[r] = "writing" /\ pending = Rows
    /\ receipts' = receipts \cup {t}
    /\ writes' = [writes EXCEPT ![t] = @ + 1]
    /\ visible' = visible \cup ({t} \X Rows)
    /\ phase' = [phase EXCEPT ![r] = "reply"] /\ active' = None /\ pending' = {}
    /\ UNCHANGED <<issued, live, expired, ticket, permit, sameChoices,
         badPermit, badExpiry, badReplay>>
Abort(r) == /\ active = r /\ phase[r] = "writing"
            /\ phase' = [phase EXCEPT ![r] = "idle"] /\ active' = None /\ pending' = {}
            /\ UNCHANGED <<issued, live, expired, receipts, writes, visible,
                 ticket, permit, sameChoices, badPermit, badExpiry, badReplay>>
Replay(r) == /\ phase[r] = "waiting" /\ ticket[r] \in receipts
             /\ permit[r] /\ (~BindChoices \/ sameChoices[r])
             /\ phase' = [phase EXCEPT ![r] = "reply"]
             /\ badReplay' = (badReplay \/ ~sameChoices[r])
             /\ UNCHANGED <<issued, live, expired, receipts, writes, visible,
                  ticket, permit, sameChoices, active, pending, badPermit, badExpiry>>
Finish(r) == /\ phase[r] \in {"waiting", "reply"}
             /\ phase' = [phase EXCEPT ![r] = "idle"]
             /\ UNCHANGED <<issued, live, expired, receipts, writes, visible,
                  ticket, permit, sameChoices, active, pending, badPermit, badExpiry, badReplay>>
\* A process crash discards volatile previews and uncommitted writes. Persistent
\* receipt and business data survive together. A lost HTTP reply is also covered.
Crash == /\ live' = {} /\ active' = None /\ pending' = {}
         /\ phase' = [r \in Requests |-> "idle"]
         /\ ticket' = [r \in Requests |-> Unknown]
         /\ permit' = [r \in Requests |-> FALSE]
         /\ sameChoices' = [r \in Requests |-> TRUE]
         /\ UNCHANGED <<issued, expired, receipts, writes, visible,
              badPermit, badExpiry, badReplay>>

Next == \/ \E t \in Tokens: Issue(t) \/ Expire(t) \/ Evict(t)
        \/ \E r \in Requests, t \in Tokens \cup {Unknown}, p,c \in BOOLEAN: Submit(r,t,p,c)
        \/ \E r \in Requests: Start(r) \/ Commit(r) \/ Abort(r) \/ Replay(r) \/ Finish(r)
        \/ \E r \in Requests, i \in Rows: WriteRow(r,i)
        \/ Crash
Spec == Init /\ [][Next]_vars

TypeOK == /\ issued \subseteq Tokens /\ live \subseteq issued /\ expired \subseteq issued
          /\ receipts \subseteq issued /\ writes \in [Tokens -> 0..2]
          /\ visible \subseteq Tokens \X Rows /\ pending \subseteq Rows
          /\ phase \in [Requests -> {"idle","waiting","writing","reply"}]
          /\ active \in Requests \cup {None}
          /\ badPermit \in BOOLEAN /\ badExpiry \in BOOLEAN /\ badReplay \in BOOLEAN
AtMostOnce == \A t \in Tokens: writes[t] <= 1
AtomicVisibility == visible = receipts \X Rows
ReceiptAgreement == \A t \in Tokens: (t \in receipts) <=> (writes[t] > 0)
NoUnauthorizedAdmission == ~badPermit
NoExpiredAdmission == ~badExpiry
ReplayBoundToChoices == ~badReplay
ExclusiveWriter == Cardinality({r \in Requests: phase[r] = "writing"}) <= 1
=============================================================================
