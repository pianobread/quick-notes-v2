namespace QuickNotes.Setup;

public enum PlanAction { Install, Update, Repair, Skip }

public sealed record PlanItem(PackInfo Pack, PlanAction Action, string Reason)
{
    public bool NeedsWork => Action != PlanAction.Skip;
}

public sealed record UpdatePlan(Manifest Manifest, IReadOnlyList<PlanItem> Items)
{
    public IEnumerable<PlanItem> Work => Items.Where(i => i.NeedsWork);
    public long DownloadBytes => Work.Sum(i => i.Pack.Size);
    public bool IsEmpty => !Work.Any();
}

public static class UpdatePlanner
{
    /// <summary>
    /// Decides, per pack, what this release changes. A pack is replaced when it is missing, when its files are damaged,
    /// or when its <c>inputsHash</c> differs from the installed one; an unchanged pack is never downloaded again, which
    /// is why that hash exists (a Windows rebuild is never byte-identical, so comparing the zips would always differ).
    /// </summary>
    /// <param name="selected">Ids to have installed. Required packs are always included.</param>
    /// <param name="filesPresent">Whether an installed pack's recorded files are all still on disk.</param>
    public static UpdatePlan Plan(Manifest manifest, InstallState? installed, IReadOnlySet<string> selected,
        Func<InstalledPack, bool>? filesPresent = null)
    {
        var items = new List<PlanItem>();
        foreach (var pack in manifest.Packs)
        {
            if (!pack.Required && !selected.Contains(pack.Id))
            {
                items.Add(new PlanItem(pack, PlanAction.Skip, "not selected"));
                continue;
            }
            if (installed is null || !installed.Packs.TryGetValue(pack.Id, out var have))
                items.Add(new PlanItem(pack, PlanAction.Install, "not installed"));
            else if (filesPresent is not null && !filesPresent(have))
                items.Add(new PlanItem(pack, PlanAction.Repair, "files are missing"));
            else if (!string.Equals(have.InputsHash, pack.InputsHash, StringComparison.Ordinal))
                items.Add(new PlanItem(pack, PlanAction.Update, "changed"));
            else
                items.Add(new PlanItem(pack, PlanAction.Skip, "unchanged"));
        }
        return new UpdatePlan(manifest, items);
    }

    /// <summary>
    /// The optional packs that are installed now, plus any the user ticked. A group is all-or-nothing: when one of its packs
    /// is selected, every pack of that group in this manifest is too, so a build that splits or adds a pack to a group the
    /// user already has brings the new part along instead of leaving the feature half installed.
    /// </summary>
    public static HashSet<string> Selection(Manifest manifest, InstallState? installed, IEnumerable<string>? extra = null)
    {
        var set = new HashSet<string>(extra ?? Enumerable.Empty<string>());
        if (installed is not null)
            foreach (var id in installed.Packs.Keys) set.Add(id);
        foreach (var p in manifest.Packs.Where(p => p.Required)) set.Add(p.Id);
        var groups = manifest.Packs.Where(p => p.Group is not null && set.Contains(p.Id)).Select(p => p.Group!).ToHashSet();
        foreach (var p in manifest.Packs.Where(p => p.Group is not null && groups.Contains(p.Group!))) set.Add(p.Id);
        return set;
    }

    /// <summary>Selection for a fresh install: required packs plus every group that is on by default.</summary>
    public static HashSet<string> DefaultSelection(Manifest manifest) =>
        manifest.Packs.Where(p => p.Required || (p.Group is not null && manifest.Groups[p.Group].Default))
                      .Select(p => p.Id).ToHashSet();
}
