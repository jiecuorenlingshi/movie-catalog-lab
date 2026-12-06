--------------------------- MODULE AccountIsolation ---------------------------
EXTENDS Naturals, FiniteSets
CONSTANTS CheckOwner, BindPreviewOwner, BindReceiptOwner, BindCacheOwner,
          CheckLive, CheckAdmin, CheckLocalClaim, CheckCSRF
Actors == {"A", "B"}
Sessions == {"sa", "sb"}
Principal(s) == IF s = "sa" THEN "A" ELSE "B"
Kinds == {"read", "write", "previewCommit", "receipt", "cache", "admin", "claim"}
Mutations == {"write", "previewCommit", "receipt", "admin", "claim"}
VARIABLES live, enabled, receipts, claimCount, claimOwner, event
vars == <<live, enabled, receipts, claimCount, claimOwner, event>>
EmptyEvent == [actor |-> "A", owner |-> "A", kind |-> "read", admitted |-> FALSE,
               valid |-> TRUE, csrf |-> TRUE, local |-> TRUE]
Init == /\ live = Sessions /\ enabled = Actors /\ receipts = {}
        /\ claimCount = 0 /\ claimOwner = "none" /\ event = EmptyEvent

Request(s, owner, kind, local, csrf) ==
  LET actor == Principal(s)
      valid == s \in live /\ actor \in enabled
      scoped == CASE kind \in {"read", "write"} -> (~CheckOwner \/ actor = owner)
                  [] kind = "previewCommit" -> (~BindPreviewOwner \/ actor = owner)
                  [] kind = "receipt" -> (~BindReceiptOwner \/ actor = owner)
                  [] kind = "cache" -> (~BindCacheOwner \/ actor = owner)
                  [] OTHER -> TRUE
      roleOK == kind \notin {"admin", "claim"} \/ ~CheckAdmin \/ actor = "A"
      ready == kind # "receipt" \/ owner \in receipts
      claimOK == kind # "claim" \/ (claimCount = 0 /\ (~CheckLocalClaim \/ local))
      admitted == (~CheckLive \/ valid) /\ (~CheckCSRF \/ kind \notin Mutations \/ csrf)
                  /\ scoped /\ roleOK /\ ready /\ claimOK
  IN /\ event' = [actor |-> actor, owner |-> owner, kind |-> kind, admitted |-> admitted,
                  valid |-> valid, csrf |-> csrf, local |-> local]
     /\ receipts' = IF admitted /\ kind = "previewCommit" THEN receipts \cup {owner} ELSE receipts
     /\ claimCount' = IF admitted /\ kind = "claim" THEN claimCount + 1 ELSE claimCount
     /\ claimOwner' = IF admitted /\ kind = "claim" THEN actor ELSE claimOwner
     /\ UNCHANGED <<live, enabled>>
Logout(s) == /\ live' = live \ {s} /\ UNCHANGED <<enabled, receipts, claimCount, claimOwner, event>>
Disable(a) == /\ enabled' = enabled \ {a}
              /\ live' = {s \in live : Principal(s) # a}
              /\ UNCHANGED <<receipts, claimCount, claimOwner, event>>
Next == (\E s \in Sessions, o \in Actors, k \in Kinds, l \in BOOLEAN, c \in BOOLEAN : Request(s,o,k,l,c))
        \/ (\E s \in Sessions : Logout(s)) \/ Disable("B")
TypeOK == /\ live \subseteq Sessions /\ enabled \subseteq Actors /\ receipts \subseteq Actors
          /\ claimCount \in 0..1 /\ claimOwner \in Actors \cup {"none"}
          /\ event \in [actor: Actors, owner: Actors, kind: Kinds, admitted: BOOLEAN,
                       valid: BOOLEAN, csrf: BOOLEAN, local: BOOLEAN]
NoCrossPrivateAccess == event.admitted /\ event.kind \in {"read","write"} => event.actor = event.owner
NoCrossPreview == event.admitted /\ event.kind = "previewCommit" => event.actor = event.owner
NoCrossReceipt == event.admitted /\ event.kind = "receipt" => event.actor = event.owner
NoCrossCache == event.admitted /\ event.kind = "cache" => event.actor = event.owner
AuthenticatedAccess == event.admitted => event.valid
CSRFBound == event.admitted /\ event.kind \in Mutations => event.csrf
AdminOnly == event.admitted /\ event.kind \in {"admin","claim"} => event.actor = "A"
LocalLegacyClaim == event.admitted /\ event.kind = "claim" => event.local
LegacyOnce == claimCount <= 1 /\ (claimCount = 1 => claimOwner = "A")
Spec == Init /\ [][Next]_vars
=============================================================================
