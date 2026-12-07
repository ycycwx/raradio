"""Opt-in Metal parity tests: RARADIO_METAL_TESTS=1 python -m unittest ...

No weights required. Ordinary discovery skips these without importing MLX.
"""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.environ.get('RARADIO_METAL_TESTS') == '1', 'explicit Metal opt-in required')
class OptimizationTests(unittest.TestCase):
    def test_reflection_and_convolution_match_without_host_copy(self):
        import mlx.core as mx
        import numpy as np
        from mlx_indextts.models.s2mel import wavenet
        from raradio.indextts_optimizations import device_pad1d, wrap_convolution
        for values, left, right in [([7.],2,3),([1.,2.],5,4),([1.,2.,3.],0,0)]:
            x = np.array(values,dtype=np.float32).reshape(1,-1,1)
            np.testing.assert_array_equal(np.asarray(device_pad1d(mx.array(x),left,right)),
                np.pad(x,((0,0),(left,right),(0,0)),mode='reflect'))
        conv = wavenet.SConv1d(2,3,kernel_size=5)
        x = mx.arange(14,dtype=mx.float32).reshape(1,2,7)
        expected = np.asarray(conv(x))
        optimized = wrap_convolution(conv)
        with patch.object(wavenet.np,'array',side_effect=AssertionError('Host copy')):
            actual = np.asarray(optimized(x))
        np.testing.assert_array_equal(actual,expected)

    def test_long_half_precision_length_regulator_stays_finite(self):
        import mlx.core as mx
        import numpy as np
        from mlx_indextts.models.s2mel.length_regulator import GroupNorm

        # Sentence-length feature blocks exceed the float16 reduction range.
        signal = np.tile(np.array([2., 4.], dtype=np.float16), (1, 512, 512))
        actual = np.asarray(GroupNorm(1, 512)(mx.array(signal)))
        reference = (signal.astype(np.float32) - 3.) / np.sqrt(1. + 1e-5)
        np.testing.assert_allclose(actual, reference, atol=1e-3)

    def test_compiled_estimator_responds_to_style_time_content_and_length(self):
        import mlx.core as mx
        import numpy as np
        from mlx_indextts.models.s2mel.cfm import CFM
        from raradio.indextts_optimizations import optimize
        mx.random.seed(19)
        cfm = CFM(in_channels=8,hidden_dim=32,num_heads=2,depth=3,
                  content_dim=16,style_dim=8,wavenet_hidden_dim=32,
                  wavenet_num_layers=2,wavenet_kernel_size=3,wavenet_p_dropout=0.)
        cfm.eval()
        inputs=[]
        for length,t in [(17,.2),(17,.8),(21,.4)]:
            args=(mx.random.normal((2,8,length)),mx.random.normal((2,8,length)),
                  mx.array([length,length-3]),mx.array([t,t]),
                  mx.random.normal((2,8)),mx.random.normal((2,length,16)))
            mx.eval(*args)
            inputs.append(args)
        expected=[np.asarray(cfm.estimator(*args)) for args in inputs]
        optimize(SimpleNamespace(s2mel_mlx=SimpleNamespace(cfm=cfm)))
        actual=[np.asarray(cfm.estimator(*args)) for args in inputs]
        for a,b in zip(actual,expected):
            np.testing.assert_allclose(a,b,atol=2e-5,rtol=2e-5)
        self.assertGreater(float(np.max(np.abs(actual[0]-actual[1]))),1e-3)
