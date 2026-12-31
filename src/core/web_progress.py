"""Count actual completed steps; this is work coverage, never a time estimate."""
from src.core.workflow_contract import selected


def planned_steps(cfg):
    # Invalid section types are reported by pipeline preflight, not by planning.
    has_profile = 'recording_profile' in cfg
    cfg = {section: value if isinstance(value, dict) else {} for section, value in cfg.items()}
    steps = ['configuration.initial', 'metadata.refresh']
    if has_profile:
        steps.append('profile.resolve')
    steps += ['jobs.'+name for name in selected(cfg, 'jobs') if name != 'write_calculation_results_excel']
    acquisitions = selected(cfg, 'aquisition')
    steps += ['aquisition.'+name for name in acquisitions]
    if acquisitions:
        steps.append('data_store.save')
    if 'fetch_gps_data' in acquisitions:
        steps.append('calculations.gps')
    if 'write_calculation_results_excel' in selected(cfg, 'jobs'):
        steps.append('jobs.write_calculation_results_excel')
    steps += ['plots.'+name for name in selected(cfg, 'plots')]
    return steps + ['web.export', 'web.finalize']


class WebProgress:
    def __init__(self, cfg, callback):
        self.plan = planned_steps(cfg)
        self.steps = {}
        self.callback = callback

    def __call__(self, value):
        self.steps[value['step']] = dict(value)
        if value['step'] not in self.plan:
            self.plan.append(value['step'])
        completed = sum(item['status'] != 'running' for item in self.steps.values())
        if self.callback:
            self.callback(dict(value, completed=completed, total=len(self.plan),
                               steps=list(self.steps.values())))
