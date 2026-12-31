"""Explicit GNSS scope and exact, gap-preserving client-side thinning."""
from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest

from src.core.gnss_options import gnss_options, thin_positions
from src.core.pipeline_result import OperationError
from src.core.workflow_contract import gnss_position_only
from src.core.calculations import run_gps_calculations

STAMP = 1788947553698727040


def positions(count=20):
    return pd.DataFrame(dict(bag_timestamp_ns=np.arange(count,dtype='int64')*1_000_000_000+STAMP,
        latitude=52.+np.arange(count)*.00001,longitude=[13.]*count,**{'status.status':[0]*count}))


def thin(frame, every=2):
    root=SimpleNamespace(gnss_heck=SimpleNamespace(nav_sat_fix=frame))
    thin_positions(root,dict(mode='positions',sample_every=every),position_only=True)
    return root.gnss_heck.nav_sat_fix


@pytest.mark.parametrize('bad',[None,[],{'mode':True},{'mode':'unknown'},{'sample_every':True},{'sample_every':1.0},{'sample_every':3},{'path':'no'}])
def test_invalid_options_are_rejected(bad):
    with pytest.raises(OperationError):gnss_options({'gnss':bad})


def test_auto_preserves_consumer_selection_but_explicit_modes_override_it():
    assert gnss_options({})==dict(mode='auto',sample_every=1)
    assert gnss_position_only({'plots':{'plot_route_map':True}})
    assert not gnss_position_only({'plots':{'plot_route_map':True},'gnss':{'mode':'full'}})
    assert gnss_position_only({'gnss':{'mode':'positions'}})


def test_stride_retains_endpoints_exact_nanoseconds_and_original_data():
    original=positions(8);result=thin(original)
    assert result.index.tolist()==[0,2,4,6,7]
    assert result.bag_timestamp_ns.tolist()==original.bag_timestamp_ns.iloc[[0,2,4,6,7]].tolist()
    assert len(original)==8 and not original.attrs
    assert result.attrs['gnss_fetch']['rows_omitted']==3
    assert result.attrs['gnss_fetch']['sampling_stage']=='client_before_cache'


def test_invalid_fixes_and_segment_edges_survive_thinning_and_calculation():
    frame=positions();frame.loc[7,'status.status']=-1;frame.loc[12,'latitude']=np.nan
    result=thin(frame,10)
    assert {0,6,7,8,11,12,13,19} <= set(result.index)
    vectors=SimpleNamespace()
    run_gps_calculations({},vectors,SimpleNamespace(gnss_heck=SimpleNamespace(nav_sat_fix=result)))
    assert vectors.quality['rejected_samples']==2
    assert vectors.quality['valid_segments']==3
    assert vectors.quality['gnss_fetch']['rows_fetched']==20


def test_thinning_cannot_hide_a_duplicate_or_reversed_clock():
    frame=positions();frame.loc[7,'bag_timestamp_ns']=frame.loc[6,'bag_timestamp_ns']
    result=thin(frame,10)
    assert {6,7,8} <= set(result.index)
    with pytest.raises(OperationError,match='strictly increasing'):
        run_gps_calculations({},SimpleNamespace(),SimpleNamespace(gnss_heck=SimpleNamespace(nav_sat_fix=result)))


def test_unthinned_data_and_empty_fixes_are_preserved():
    for frame in (positions(0),positions(4)):
        result=thin(frame,1)
        assert result is frame
        assert result.attrs['gnss_fetch']['rows_omitted']==0


def test_cache_round_trip_preserves_thinning_provenance_and_source_times(tmp_path):
    from src.core.data_store import save_extracted_data, load_combined_extracted_data
    result=thin(positions(8))
    cfg={'paths':{'cache_dir':str(tmp_path)},'time_window':{'bagfolder_name':'run'}}
    save_extracted_data(cfg,SimpleNamespace(gnss_heck=SimpleNamespace(nav_sat_fix=result)))
    restored=load_combined_extracted_data(cfg).run.gnss_heck.nav_sat_fix
    pd.testing.assert_frame_equal(restored,result)
    assert restored.attrs['gnss_fetch']==result.attrs['gnss_fetch']
