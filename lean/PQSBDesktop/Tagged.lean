/-
The forgery bound of a lock with tags over groups, for any number of positions and any pool rule.

`pqsb-lean` proves the bound for one layout (`PQSB.relaxed_alpha_tagged`, `PQSB.tagged_forgery_lt`: 8 positions,
3 tags, the pool rule of schedule `AllBlCllllf 422`). Its proof uses the pool rule in one place only: to name the
orders a forger may try. This file states the same bound with the pool rule as a parameter `acc`, and proves it from
the same general lemma of `pqsb-lean`, `PQSB.relaxed_alpha_assign`. `Layouts.lean` then gives `acc` for the other
two layouts of `qsb2/p2wsh_tags.py`.

Written by hand. Nothing here is specific to a layout.
-/
import PQSB

set_option linter.concreteInstances false

namespace PQSBDesktop

open PQSB Finset

/-- **An arrangement of a disclosure** `(G, Tg)` under the check `acc`: an injective order `f` of the disclosed
openings over the `h` positions and an injective aim `g` of disclosed tags at the `c` groups, that `acc` accepts.
With `acc = PQSB.TagAccepts N` this is `PQSB.IsTagArrangement`. -/
def IsArr {N h c : ℕ} (acc : (Fin h → Fin N) → (Fin c → Fin N) → Prop) (G Tg : Finset (Fin N))
    (f : Fin h → Fin N) (g : Fin c → Fin N) : Prop :=
  Function.Injective f ∧ univ.image f = G ∧ Function.Injective g ∧ (∀ k, g k ∈ Tg) ∧ acc f g

open scoped Classical in
/-- The number of arrangements (pairs of an order and an aim) of a disclosure `(G, Tg)` under `acc`. This is what
`arrangements` of `p2wsh_tags.py` counts, when `acc` is the layout's pool rule. -/
noncomputable def arrCount {N h c : ℕ} (acc : (Fin h → Fin N) → (Fin c → Fin N) → Prop)
    (G Tg : Finset (Fin N)) : ℕ :=
  (univ.filter fun p : (Fin h → Fin N) × (Fin c → Fin N) => IsArr acc G Tg p.1 p.2).card

/-- For upstream's layout the definitions are upstream's. -/
theorem isArr_tagAccepts {N : ℕ} (G Tg : Finset (Fin N)) (f : Fin 8 → Fin N) (g : Fin 3 → Fin N) :
    IsArr (TagAccepts N) G Tg f g ↔ IsTagArrangement N G Tg f g := Iff.rfl

section Model

variable [Fact secpQ.Prime] {E : Type*} [AddCommGroup E] [Module (ZMod secpQ) E]

open scoped Classical in
/-- **secp256k1 forgery bound for a lock with tags, any layout.** The digest vectors accepted under some
arrangement of the disclosure number at most `arrNum A D` out of `q^(h+1)`, with `A` the number of arrangements. -/
theorem layout_secp (C : CurveData secpQ E) (hr : C.r.val = secpR) (hc : C.c = secpP - secpQ)
    {N h c : ℕ} (acc : (Fin h → Fin N) → (Fin c → Fin N) → Prop) (D : Fin h → ℕ)
    (hD : ∀ i, D i ≤ 59) (s : Fin N → ZMod secpQ) (y0 y1 : Fin h → Fin 256 → ZMod secpQ)
    (G Tg : Finset (Fin N)) :
    (univ.filter fun z : Fin (h + 1) → ZMod secpQ =>
        ∃ f : Fin h → Fin N, ∃ g : Fin c → Fin N, IsArr acc G Tg f g ∧
          ∀ i, RelaxedAccepts C (D i) (s (f i)) (y0 i) (y1 i) (z i.succ) (z i.castSucc)).card
      ≤ arrNum (arrCount acc G Tg) D := by
  have he : ∀ d : ℕ, d - 7 - 21 = d - 28 := fun d => by omega
  have hL : ∀ i, 2 * Lmax (D i - 7 - derLen C.r.val) < secpQ := by
    intro i
    rw [hr, derLen_secpR, he]; exact two_Lmax_lt_secpQ (hD i)
  have hfr := C.fiber_r secpQ_ne_two (by rw [hc, hr]; exact secpR_ge.1)
  have hneg : C.c ≤ (-C.r).val := by rw [hc, neg_r_val C hr]; exact secpR_ge.2
  by_cases hG : G.card = h
  · -- the orders for which some aim is accepted
    have h1 := relaxed_alpha_assign C secpQ_ne_two hfr hneg D hL s y0 y1 G
      (univ.filter fun f : Fin h → Fin N => ∃ g : Fin c → Fin N, IsArr acc G Tg f g)
      (fun f hf => by
        obtain ⟨g, hinj, himg, -⟩ := (mem_filter.mp hf).2
        exact ⟨hinj, fun i => himg ▸ mem_image_of_mem _ (mem_univ i)⟩)
    rw [hG] at h1
    simp only [hr, derLen_secpR, he, excCount_secp C hr hc] at h1
    -- the orders are at most the pairs
    have hle : (univ.filter fun f : Fin h → Fin N => ∃ g : Fin c → Fin N, IsArr acc G Tg f g).card
        ≤ arrCount acc G Tg := by
      unfold arrCount
      refine le_trans (card_le_card (t := (univ.filter fun p : (Fin h → Fin N) × (Fin c → Fin N) =>
        IsArr acc G Tg p.1 p.2).image Prod.fst) ?_) card_image_le
      intro f hf
      obtain ⟨g, hg⟩ := (mem_filter.mp hf).2
      exact mem_image.mpr ⟨(f, g), mem_filter.mpr ⟨mem_univ _, hg⟩, rfl⟩
    have h2 : arrNum (univ.filter fun f : Fin h → Fin N =>
          ∃ g : Fin c → Fin N, IsArr acc G Tg f g).card D ≤ arrNum (arrCount acc G Tg) D := by
      unfold arrNum arrMain
      gcongr
    refine le_trans (le_trans (card_le_card ?_) h1) h2
    intro z hz
    rw [mem_filter] at hz ⊢
    obtain ⟨f, g, hf, hacc⟩ := hz.2
    exact ⟨mem_univ _, f, mem_filter.mpr ⟨mem_univ _, g, hf⟩, hacc⟩
  · have hempty : (univ.filter fun z : Fin (h + 1) → ZMod secpQ =>
        ∃ f : Fin h → Fin N, ∃ g : Fin c → Fin N, IsArr acc G Tg f g ∧
          ∀ i, RelaxedAccepts C (D i) (s (f i)) (y0 i) (y1 i) (z i.succ) (z i.castSucc)) = ∅ := by
      refine filter_eq_empty_iff.mpr fun z _ => ?_
      rintro ⟨f, g, ⟨hinj, himg, -⟩, -⟩
      exact hG (by rw [← himg, card_image_of_injective _ hinj, card_univ, Fintype.card_fin])
    rw [hempty, card_empty]
    exact Nat.zero_le _

open scoped Classical in
/-- **From a numerical certificate to the forger's chance, any layout.** If the disclosure leaves at most `A`
arrangements and `arrNum A D ^ k · 2^e < (q^(h+1))^k`, the part `α` of digest vectors accepted satisfies
`α^k · 2^e < 1`, that is `α < 2^(-e/k)`. The form of `PQSB.tagged_forgery_lt`. -/
theorem layout_forgery_lt (C : CurveData secpQ E) (hr : C.r.val = secpR) (hc : C.c = secpP - secpQ)
    {N h c : ℕ} (acc : (Fin h → Fin N) → (Fin c → Fin N) → Prop) (D : Fin h → ℕ)
    (hD : ∀ i, D i ≤ 59) (s : Fin N → ZMod secpQ) (y0 y1 : Fin h → Fin 256 → ZMod secpQ)
    (G Tg : Finset (Fin N)) (A : ℕ) (hA : arrCount acc G Tg ≤ A) (m : ℕ) (hm : m = h + 1) (k e : ℕ)
    (hnum : arrNum A D ^ k * 2 ^ e < (secpQ ^ m) ^ k) :
    (((univ.filter fun z : Fin (h + 1) → ZMod secpQ =>
        ∃ f : Fin h → Fin N, ∃ g : Fin c → Fin N, IsArr acc G Tg f g ∧
          ∀ i, RelaxedAccepts C (D i) (s (f i)) (y0 i) (y1 i) (z i.succ) (z i.castSucc)).card : ℚ)
        / (secpQ : ℚ) ^ m) ^ k * 2 ^ e < 1 := by
  subst hm
  have hb : 0 < secpQ ^ (h + 1) := pow_pos secpQ_pos _
  have e' : ((secpQ ^ (h + 1) : ℕ) : ℚ) = (secpQ : ℚ) ^ (h + 1) := by push_cast; rfl
  rw [← e']
  refine ratio_pow_lt_one hb (lt_of_le_of_lt ?_ hnum)
  have h1 := layout_secp C hr hc acc D hD s y0 y1 G Tg
  have h2 : arrNum (arrCount acc G Tg) D ≤ arrNum A D := by
    unfold arrNum arrMain
    gcongr
  exact Nat.mul_le_mul_right _ (Nat.pow_le_pow_left (h1.trans h2) k)

end Model

end PQSBDesktop
