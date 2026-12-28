from dataclasses import replace
import json
import pytest
from opendryfire import artwork
from opendryfire.artwork_geometry import ArtworkElement
from opendryfire.game_config import GameConfig, Objective, PrintSize, save_game, load_game, duplicate_game, delete_game, list_games

def test_game_config_print_size_and_crud(tmp_path):
    image = tmp_path / 'neutral.png'
    image.write_bytes(b'neutral')
    preset = artwork.ArtworkPreset('Neutral', str(image.resolve()), artwork.validate_source(image, 600, 400), (600, 400), True,
                                   geometry=(ArtworkElement('area-1', 'rect', ((1, 1), (20, 20))),))
    artwork.save_preset(preset, tmp_path)
    size = PrintSize.proportional('6 in', (600, 400))
    config = GameConfig('Arcade', 'Neutral', size, (Objective('area-1', 10),), True, 'highest points', 30.0, 2.0, True)
    save_game(config, tmp_path, tmp_path)
    assert load_game('Arcade', tmp_path) == config
    assert json.loads((tmp_path / 'games' / 'Arcade.json').read_text())['version'] == 2
    assert duplicate_game('Arcade', 'Copy', tmp_path).name == 'Copy'
    with pytest.raises(ValueError): duplicate_game('Arcade', 'copy', tmp_path)
    delete_game('Copy', tmp_path)
    assert list_games(tmp_path) == ['Arcade']
    with pytest.raises(ValueError, match='aspect ratio'):
        replace(config, print_size=PrintSize('6 in', '1 in')).validate(tmp_path)
    with pytest.raises(ValueError, match='area IDs'):
        replace(config, stages=(replace(config.stages[0], entries=(replace(config.stages[0].entries[0], area_id='missing'),)),)).validate(tmp_path)
    artwork.delete_preset('Neutral', tmp_path)
    assert config.artwork_problem(tmp_path)
    assert load_game('Arcade', tmp_path) == config

    with pytest.raises(FileNotFoundError):
        save_game(replace(config, name='Missing artwork'), tmp_path, tmp_path)
    assert list_games(tmp_path) == ['Arcade']

