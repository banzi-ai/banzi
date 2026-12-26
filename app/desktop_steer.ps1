# From the native queue, invoke only the exact matching Feishu or web row.
# Do not change the focused chat, type into a composer or delete a row.
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes

function Get-BanziLabelText([string]$Text) {
    return ($Text -replace '\s+', ' ').Trim()
}

function Get-BanziQueuePreview([string]$Text) {
    # The accessibility label uses an 80-character preview, including ….
    # The one-line visual clip at the edge of the screen is not this label.
    $value = [Globalization.StringInfo]::new($Text)
    if ($value.LengthInTextElements -gt 80) {
        return $value.SubstringByTextElements(0,79) + '…'
    }
    return $Text
}

function Test-BanziQueueLabel([string]$Label,[string]$Prefix,[string]$Text) {
    if (!$Label.StartsWith($Prefix,[StringComparison]::Ordinal)) { return $false }
    $rendered = Get-BanziLabelText $Label.Substring($Prefix.Length)
    if (!$rendered) { return $false }
    $full = Get-BanziLabelText $Text
    $preview = Get-BanziLabelText (Get-BanziQueuePreview $Text)
    return $rendered.Equals($full,[StringComparison]::Ordinal) -or
           $rendered.Equals($preview,[StringComparison]::Ordinal)
}

function Get-BanziQueueRow($Document,$Button,$Request) {
    $control = [System.Windows.Automation.ControlType]
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $pos = $Request.index
    if ($Document.Current.Name -cne $Request.title -or
        $Button.Current.ControlType -ne $control::Button -or $Button.Current.Name -cne '引导') { return 'control-mismatch' }
    $entry = $walker.GetPreviousSibling($Button)
    if (!$entry -or $entry.Current.ControlType -ne $control::Group -or
        !(Test-BanziQueueLabel $entry.Current.Name "预览排队中的第 $pos 条消息：" $Request.text)) { return 'preview-mismatch' }
    $other = $walker.GetNextSibling($Button)
    if (!$other -or $other.Current.ControlType -ne $control::Button) { return 'sibling-mismatch' }
    # The current and previous releases use different labels. Never match
    # a different position, or accept mixed layouts for move and delete.
    if ($other.Current.Name -ceq "删除队列中第 $pos 条消息") {
        $move = "调整队列中第 $pos 条消息的顺序："
    } elseif ($other.Current.Name -ceq '删除排队的消息') {
        $move = "调整队列中第 $pos 条消息的位置："
    } else { return 'sibling-mismatch' }
    $handle = $walker.GetPreviousSibling($entry)
    if ($Request.count -gt 1) {
        if (!$handle -or $handle.Current.ControlType -ne $control::Button -or
            !(Test-BanziQueueLabel $handle.Current.Name $move $Request.text)) { return 'order-mismatch' }
    } elseif ($handle -and $handle.Current.Name -like '调整队列*') { return 'order-mismatch' }
    if (!$Button.Current.IsEnabled) { return 'disabled' }
    return 'matched'
}

function Invoke-BanziQueueDocument($Request,$Documents) {
    $element = [System.Windows.Automation.AutomationElement]
    $tree = [System.Windows.Automation.TreeScope]
    $control = [System.Windows.Automation.ControlType]
    if (!$Request.title -or !$Request.text -or $Request.index -lt 1 -or $Request.index -gt $Request.count) { return 'invalid' }
    $target = [System.Windows.Automation.AndCondition]::new(
        [System.Windows.Automation.PropertyCondition]::new($element::ControlTypeProperty,$control::Button),
        [System.Windows.Automation.PropertyCondition]::new($element::NameProperty,'引导'))
    $matchesFound = @()
    $reason = 'no-document'
    foreach ($doc in $Documents) {
        if ($doc.Current.Name -cne $Request.title) {continue}
        $reason = 'no-button'
        foreach ($button in $doc.FindAll($tree::Descendants,$target)) {
            $reason = Get-BanziQueueRow $doc $button $Request
            if ($reason -eq 'matched') { $matchesFound += @{doc=$doc;button=$button} }
        }
    }
    if ($matchesFound.Count -eq 0) {return $reason}
    if ($matchesFound.Count -ne 1) {return 'ambiguous'}
    $pick = $matchesFound[0]
    $action = $pick.button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
    if ((Get-BanziQueueRow $pick.doc $pick.button $Request) -ne 'matched') {return 'row-changed'}
    if ($Request.invoke -eq $true) {
        $action.Invoke()
        return 'invoked'
    }
    return 'matched'
}

function Invoke-BanziQueueEntry($Request,$Roots) {
    $element = [System.Windows.Automation.AutomationElement]
    $tree = [System.Windows.Automation.TreeScope]
    $docs = [System.Windows.Automation.PropertyCondition]::new(
        $element::ControlTypeProperty,[System.Windows.Automation.ControlType]::Document)
    $documents = @(foreach ($root in $Roots) { $root.FindAll($tree::Descendants,$docs) })
    return Invoke-BanziQueueDocument -Request $Request -Documents $documents
}

if ($MyInvocation.InvocationName -ne '.') {
    $ErrorActionPreference = 'Stop'
    [Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
    try {
        $request = [Console]::ReadLine() | ConvertFrom-Json
        if ($request.text -isnot [string] -or
            !($request.text.StartsWith('【飞书】',[StringComparison]::Ordinal) -or
              $request.text.StartsWith('【web】',[StringComparison]::Ordinal))) {exit 1}
        $apps = @(Get-Process -Name ChatGPT,Codex -ErrorAction SilentlyContinue | Where-Object {
            $_.Path -match '\\WindowsApps\\OpenAI\.Codex_[^\\]+\\app\\(ChatGPT|Codex)\.exe$'
        })
        $roots = @([System.Windows.Automation.AutomationElement]::RootElement.FindAll(
            [System.Windows.Automation.TreeScope]::Children,[System.Windows.Automation.Condition]::TrueCondition) |
            Where-Object { $_.Current.ProcessId -in $apps.Id })
        $result = Invoke-BanziQueueEntry -Request $request -Roots $roots
        Write-Output $result
        if ($result -notin 'invoked','matched') {exit 1}
    } catch {Write-Output 'automation-error';exit 1}
}
