import json

from django.core.management.base import BaseCommand, CommandError

from apps.core.asyncrun import run_service
from apps.sim import runner
from apps.sim.scenario import ScenarioError, load
from apps.sim.setup import map_id, prepare


class Command(BaseCommand):
    help = ('Runs a simulator scenario from scenarios/ (build spec S4): live, its robots talk VDA 5050 over MQTT '
            'to the running bridge and fleetcore; with --headless, the engine runs alone as fast as it can.')

    def add_arguments(self, parser):
        parser.add_argument('--scenario', required=True, help='A file name in scenarios/, without .yaml.')
        parser.add_argument('--seed', type=int, help="Defaults to the scenario's seed.")
        parser.add_argument('--speed', type=float, help="Times real time, live only (the scenario's by default).")
        parser.add_argument('--duration', type=float, help="Simulated seconds (the scenario's by default).")
        parser.add_argument('--headless', action='store_true')

    def handle(self, *args, **options):
        try:
            scenario, _text = load(options['scenario'])
        except ScenarioError as exc:
            raise CommandError(str(exc))
        if options['headless']:
            stats = runner.headless(scenario, options['seed'], options['duration'])
        else:
            speed = options['speed'] or scenario.speed
            try:
                runner.check_speed(speed)
            except runner.RunError as exc:
                raise CommandError(str(exc))
            version, robots = prepare(scenario)
            missions = len(scenario.mission_list(options['seed'], options['duration']))
            self.stdout.write(f'{len(robots)} robots on {version.floor} (map {map_id(version)}); '
                              f'running at {speed}x' + (f', asking for {missions} missions' if missions else '')
                              + '. Ctrl+C stops.')
            result = {}
            submit_mission = runner.workload_submitter(version.floor)   # reads stations: not in the event loop

            async def main(stop):
                result['stats'] = await runner.live(
                    scenario, seed=options['seed'], speed=speed, duration_s=options['duration'],
                    map_id=map_id(version), run_label='run_sim', should_stop=stop.is_set,
                    submit_mission=submit_mission)

            run_service(main)
            stats = result.get('stats')
            if stats is None:
                raise CommandError('The run was interrupted before it finished.')
        self.stdout.write(json.dumps(stats, indent=2))
