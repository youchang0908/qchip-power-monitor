import React from 'react';
import {createRoot} from 'react-dom/client';
import {PowerPanel} from './PowerPanel.jsx';
import {LocalTransport} from './transport.js';
import './host.css';
createRoot(document.getElementById('root')).render(<PowerPanel transport={new LocalTransport()}/>);
